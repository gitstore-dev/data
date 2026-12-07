import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bundles
import rbac_demo
import rbac_demo_v2
import seed_v2


ROOT = Path(__file__).resolve().parents[1]


class RbacDemoV2Tests(unittest.TestCase):
    def setUp(self):
        work = ROOT / "dist"
        work.mkdir(exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(dir=work)
        self.addCleanup(self.temporary.cleanup)
        self.output = Path(self.temporary.name) / "package"
        self.metadata = rbac_demo_v2.metadata()
        self.snapshot = rbac_demo_v2.snapshot()
        self.inputs = {
            entry["path"]: ROOT / entry["path"]
            for entry in self.snapshot["resources"]
        }
        self.inputs["LICENSE"] = ROOT / "LICENSE"

    def test_versioned_source_is_locked_separately_from_v1_source(self):
        rbac_demo_v2.verify_lock(self.snapshot)
        self.assertEqual("0.2.0", self.metadata["dataset_version"])
        self.assertEqual(
            [{"kind": "Group", "name": "system:group:demo-readers"}],
            yaml.safe_load((ROOT / rbac_demo_v2.BINDING_PATH).read_bytes())["spec"]["subjects"],
        )
        self.assertEqual("0.1.0", rbac_demo.snapshot()["dataset_version"])
        v1_binding = ROOT / "datasets/rbac-demo/demo-repository-reader-binding.yaml"
        self.assertIn(b"name: demo-readers", v1_binding.read_bytes())

    def test_v2_package_uses_trusted_directory_group_and_v2_profile_paths(self):
        lock = (ROOT / rbac_demo_v2.LOCK_PATH).read_bytes()
        result = seed_v2.build(
            self.output, self.metadata, self.inputs, "a" * 40, bundles.sha256(lock), True
        )
        bundle = bundles.verify_package(self.output, result["oci_manifest"]["digest"])
        self.assertEqual("0.2.0", bundle["dataset"]["version"])
        self.assertEqual(["system:group:demo-readers"], bundle["requirements"]["groups"])
        self.assertEqual(
            {"resources/access/demo-repository-reader.yaml",
             "resources/access/demo-repository-reader-binding.yaml"},
            {item["path"] for item in bundle["files"] if item["path"].startswith("resources/")},
        )

    def test_future_binding_does_not_change_v1_source(self):
        v1_metadata = rbac_demo.snapshot()
        v1_binding = ROOT / "datasets/rbac-demo/demo-repository-reader-binding.yaml"
        future_binding = ROOT / rbac_demo_v2.BINDING_PATH
        self.assertNotEqual(v1_binding.read_bytes(), future_binding.read_bytes())
        self.assertEqual("0.1.0", v1_metadata["dataset_version"])


if __name__ == "__main__":
    unittest.main()
