import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bundles
import seed_v2


class SharedSeedTests(unittest.TestCase):
    def setUp(self):
        work = bundles.ROOT / "dist"
        work.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=work)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.inputs = {
            "LICENSE": (bundles.ROOT / "LICENSE").read_bytes(),
            "resources/catalog/root.md": b"---\napiVersion: catalog.gitstore.dev/v1beta1\nkind: CategoryTaxonomy\nmetadata:\n  name: root\nspec:\n  title: Root\n---\nRoot\n",
            "resources/catalog/child.md": b"---\napiVersion: catalog.gitstore.dev/v1beta1\nkind: CategoryTaxonomy\nmetadata:\n  name: child\nspec:\n  title: Child\n  parentRef:\n    name: root\n---\nChild\n",
            "resources/access/role.yaml": b"apiVersion: rbac.authorization.gitstore.dev/v1beta1\nkind: Role\nmetadata:\n  name: reader\nspec:\n  rules:\n    - resources: [repository/contents]\n      verbs: [read]\n",
            "resources/access/binding.yaml": b"apiVersion: rbac.authorization.gitstore.dev/v1beta1\nkind: RoleBinding\nmetadata:\n  name: binding\nspec:\n  roleRef:\n    kind: Role\n    name: reader\n  subjects:\n    - kind: Group\n      name: staff\n",
        }
        self.records = []
        for path, api, kind, name, deps in [
            ("resources/catalog/root.md", bundles.API, "CategoryTaxonomy", "root", []),
            ("resources/catalog/child.md", bundles.API, "CategoryTaxonomy", "child", ["resources/catalog/root.md"]),
            ("resources/access/role.yaml", bundles.RBAC_API, "Role", "reader", []),
            ("resources/access/binding.yaml", bundles.RBAC_API, "RoleBinding", "binding", ["resources/access/role.yaml"]),
        ]:
            data = self.inputs[path]
            self.records.append({"path": path, "apiVersion": api, "kind": kind, "name": name,
                                 "bytes": len(data), "sha256": bundles.sha256(data), "depends_on": deps})
        self.metadata = {"format_version": 2, "dataset_version": "1.2.3",
                         "selection": "example", "inventory": self.records}
        self.context = {"name": "another-dataset", "licenses": ["LICENSE"], "groups": ["staff"]}

    def package(self, name, metadata=None, inputs=None, context=None):
        return bundles.write_package(self.root / name, metadata or self.metadata, inputs or self.inputs,
                                     "a" * 40, "b" * 64, bundles.V2_FORMAT, context or self.context)

    def test_generic_mixed_dataset_determinism_and_preflight(self):
        first = self.package("one")
        self.assertEqual(first, self.package("two"))
        vectors = Path(__file__).parent / "fixtures/seed-v2/vectors.json"
        self.assertEqual(first, json.loads(vectors.read_bytes()))
        bundle = bundles.verify_package(self.root / "one", first["oci_manifest"]["digest"])
        self.assertEqual(bundle["requirements"]["groups"], ["staff"])
        self.assertEqual(bundle["dataset"]["name"], "another-dataset")
        self.assertEqual(bundle["resources"]["resources"], 4)
        output = self.root / "extract"
        with self.assertRaisesRegex(ValueError, "target lacks required"):
            bundles.verify_package(self.root / "one", extract_to=output,
                                   capabilities=[bundles.CAPABILITY], resource_apis=[bundles.API])
        self.assertFalse(output.exists())
        bundles.verify_package(self.root / "one", extract_to=output, capabilities=[bundles.CAPABILITY],
                               resource_apis=[bundles.API, bundles.RBAC_API])
        self.assertEqual((output / "resources/catalog/child.md").read_bytes(),
                         self.inputs["resources/catalog/child.md"])

    def test_unknown_api_bad_order_and_undeclared_group_rejected(self):
        for mutation in ("api", "order", "dependency", "groups"):
            metadata, context = copy.deepcopy(self.metadata), copy.deepcopy(self.context)
            if mutation == "api":
                metadata["inventory"][0]["apiVersion"] = "unknown/v1"
            elif mutation == "order":
                metadata["inventory"][0:2] = reversed(metadata["inventory"][0:2])
            elif mutation == "dependency":
                metadata["inventory"][1]["depends_on"] = []
            else:
                context["groups"] = []
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self.package("bad", metadata=metadata, context=context)
            self.assertFalse((self.root / "bad").exists())

    def test_group_names_are_exact_bounded_identifiers_not_dns_names(self):
        path = "resources/access/binding.yaml"
        for index, group in enumerate(("system:group:demo-readers", "Team:Sales", "System:staff",
                                       "é:Readers", "e\u0301:Readers")):
            inputs = dict(self.inputs)
            inputs[path] = inputs[path].replace(
                b"name: staff", f'name: "{group}"'.encode("utf-8")
            )
            metadata = copy.deepcopy(self.metadata)
            record = metadata["inventory"][-1]
            record["bytes"] = len(inputs[path])
            record["sha256"] = bundles.sha256(inputs[path])
            context = {**self.context, "groups": [group]}
            result = self.package(f"group-{index}", metadata=metadata,
                                  inputs=inputs, context=context)
            bundle = bundles.verify_package(
                self.root / f"group-{index}", result["oci_manifest"]["digest"]
            )
            self.assertEqual([group], bundle["requirements"]["groups"])

        for group in ("", " \t ", "bad\nname", "x" * 257):
            inputs = dict(self.inputs)
            inputs[path] = inputs[path].replace(
                b"name: staff", b"name: " + json.dumps(group).encode("utf-8")
            )
            metadata = copy.deepcopy(self.metadata)
            record = metadata["inventory"][-1]
            record["bytes"] = len(inputs[path])
            record["sha256"] = bundles.sha256(inputs[path])
            context = {**self.context, "groups": [group]}
            with self.subTest(group=repr(group)), self.assertRaises(ValueError):
                self.package("invalid-group", metadata=metadata, inputs=inputs, context=context)
            self.assertFalse((self.root / "invalid-group").exists())

    def test_existing_rbac_conversion(self):
        paths = ["datasets/rbac-demo/demo-repository-reader.yaml",
                 "datasets/rbac-demo/demo-repository-reader-binding.yaml", "LICENSE"]
        inputs = {path: bundles.ROOT / path for path in paths}
        old = bundles.rbac_metadata("1.2.3", inputs)
        result = seed_v2.build(self.root / "rbac", old, inputs, "a" * 40, "b" * 64, True)
        bundle = bundles.verify_package(self.root / "rbac", result["oci_manifest"]["digest"])
        self.assertEqual(bundle["dataset"]["selection"], "demo")
        self.assertEqual(bundle["requirements"]["groups"], ["demo-readers"])

    def test_self_consistent_invalid_resource_is_rejected(self):
        for before, after in [(b"kind: Group", b"kind: User"),
                              (b"name: reader", b"name: missing")]:
            inputs = dict(self.inputs)
            path = "resources/access/binding.yaml"
            inputs[path] = inputs[path].replace(before, after)
            metadata = copy.deepcopy(self.metadata)
            record = metadata["inventory"][-1]
            record["bytes"] = len(inputs[path])
            record["sha256"] = bundles.sha256(inputs[path])
            with self.subTest(after=after), self.assertRaises(ValueError):
                self.package("bad", metadata=metadata, inputs=inputs)
            self.assertFalse((self.root / "bad").exists())


if __name__ == "__main__":
    unittest.main()
