import json
import unittest
from pathlib import Path

import yaml

from tools import rbac_demo


ROOT = Path(__file__).resolve().parents[1]


class RbacDemoTests(unittest.TestCase):
    def setUp(self):
        self.metadata = json.loads((ROOT / rbac_demo.METADATA_PATH).read_text(encoding="utf-8"))
        self.documents = {
            entry["path"]: yaml.safe_load((ROOT / entry["path"]).read_text(encoding="utf-8"))
            for entry in self.metadata["resources"]
        }

    def test_inventory_is_locked(self):
        current = rbac_demo.snapshot()
        rbac_demo.verify_lock(current)
        paths = [entry["path"] for entry in current["inventory"]]
        self.assertEqual(paths, sorted(paths))
        self.assertIn("datasets/rbac-demo.json", paths)

    def test_group_binding_and_role_reference_are_closed(self):
        rbac_demo._validate_dataset(self.metadata, self.documents)
        binding = self.documents[self.metadata["resources"][1]["path"]]
        binding["spec"]["roleRef"]["name"] = "missing-role"
        with self.assertRaisesRegex(ValueError, "must refer"):
            rbac_demo._validate_dataset(self.metadata, self.documents)

    def test_permissions_cannot_expand_beyond_repository_read(self):
        role = self.documents[self.metadata["resources"][0]["path"]]
        role["spec"]["rules"][0]["verbs"].append("delete")
        with self.assertRaisesRegex(ValueError, "only read"):
            rbac_demo._validate_dataset(self.metadata, self.documents)

    def test_binding_does_not_create_group_identity(self):
        binding = self.documents[self.metadata["resources"][1]["path"]]
        self.assertEqual(binding["spec"]["subjects"], [{"kind": "Group", "name": "demo-readers"}])
        self.assertIn("does not create identities", self.metadata["identityPrerequisite"])

    def test_yaml_reader_rejects_duplicate_keys(self):
        source = "apiVersion: first\napiVersion: second\n"
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            rbac_demo._read_yaml_from_text(source)


if __name__ == "__main__":
    unittest.main()
