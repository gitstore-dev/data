import gzip
import io
import json
import copy
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bundles
import rbac_demo

FIXTURE = Path(__file__).resolve().parent / "fixtures/rbac-seed-v1"
ROLE = "datasets/rbac-demo/demo-repository-reader.yaml"
BINDING = "datasets/rbac-demo/demo-repository-reader-binding.yaml"


class RbacBundleTests(unittest.TestCase):
    def setUp(self):
        work = bundles.ROOT / "dist"
        work.mkdir(exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(dir=work)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.inputs = {"LICENSE": (FIXTURE / "LICENSE").read_bytes()}
        self.inputs[ROLE] = (FIXTURE / "demo-reader.yaml").read_bytes()
        self.inputs[BINDING] = (FIXTURE / "demo-readers.yaml").read_bytes()

    def package(self, name, inputs=None):
        inputs = self.inputs if inputs is None else inputs
        metadata = bundles.rbac_metadata("0.0.0-fixture", inputs)
        return bundles.write_package(self.root / name, metadata, inputs, "a" * 40, "b" * 64,
                                     package_format=bundles.RBAC_FORMAT)

    def test_independent_fixture_is_deterministic_and_preserves_resources(self):
        first = self.package("first")
        second = self.package("second")
        self.assertEqual(first, second)
        self.assertEqual(first, json.loads((FIXTURE / "vectors.json").read_bytes()))
        a, b = self.root / "first", self.root / "second"
        self.assertEqual({p.relative_to(a): p.read_bytes() for p in a.rglob("*") if p.is_file()},
                         {p.relative_to(b): p.read_bytes() for p in b.rglob("*") if p.is_file()})
        output = self.root / "unpacked"
        bundle = bundles.verify_package(a, first["oci_manifest"]["digest"], extract_to=output)
        self.assertEqual(bundle["requirements"], {"resource_apis": [bundles.RBAC_API], "capabilities": []})
        for path, content in self.inputs.items():
            self.assertEqual(content, (output / path).read_bytes())

    def test_target_preflight_rejects_category_api_before_extraction(self):
        identity = self.package("package")
        archive = self.root / "package/seed.tar.gz"
        output = self.root / "unpacked"
        with self.assertRaisesRegex(ValueError, "target lacks required resource APIs"):
            bundles.verify_archive(archive, identity["archive"]["digest"], extract_to=output,
                                   capabilities=[bundles.CAPABILITY], resource_apis=[bundles.API])
        self.assertFalse(output.exists())
        bundles.verify_archive(archive, identity["archive"]["digest"], capabilities=[], resource_apis=[bundles.RBAC_API])
        bundles.verify_archive(archive, identity["archive"]["digest"], resource_apis=[bundles.RBAC_API])
        result = subprocess.run([sys.executable, str(bundles.ROOT / "tools/bundles.py"), "verify",
                                 "--package", str(self.root / "package"), "--target-api", bundles.RBAC_API],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_resources_do_not_publish_package(self):
        role = ROLE
        binding = BINDING
        for path, original, replacement in [
            (role, b"rbac.authorization.gitstore.dev/v1beta1", b"catalog.gitstore.dev/v1beta1"),
            (role, b"  name: demo-repository-reader", b"  name: demo-repository-reader\n  namespace: leaked"),
            (binding, b"    name: demo-repository-reader", b"    name: absent"),
            (binding, b"kind: Group", b"kind: User"),
            (role, b"kind: Role\n", b"kind: Role\nkind: Role\n"),
            (role, b"[repository/contents]", b"[product]"),
            (role, b"[read]", b"[write]"),
            (binding, b"name: demo-readers", b"name: other-readers"),
        ]:
            inputs = dict(self.inputs)
            inputs[path] = inputs[path].replace(original, replacement)
            with self.subTest(path=path, replacement=replacement), self.assertRaises(ValueError):
                self.package("rejected", inputs)
            self.assertFalse((self.root / "rejected").exists())

    def test_declared_api_and_package_media_are_not_interchangeable(self):
        self.package("package")
        package = self.root / "package"
        with tarfile.open(package / "seed.tar.gz") as archive:
            entries = [(member.name, archive.extractfile(member).read()) for member in archive]
        manifest = json.loads(entries[0][1])
        manifest["requirements"]["resource_apis"] = [bundles.API]
        for _ in range(10):
            content = bundles.encoded(manifest)
            size = len(content) + sum(len(data) for _, data in entries[1:])
            if size == manifest["expanded_bytes"]:
                break
            manifest["expanded_bytes"] = size
        entries[0] = ("bundle.json", bundles.encoded(manifest))
        archive_path = self.root / "wrong-api.tar.gz"
        with archive_path.open("wb") as raw, gzip.GzipFile(fileobj=raw, filename="", mode="wb", mtime=0, compresslevel=9) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.USTAR_FORMAT) as tar:
                for name, content in entries:
                    tar.addfile(bundles.header(name, len(content)), io.BytesIO(content))
        with self.assertRaisesRegex(ValueError, "unsupported resource API"):
            bundles.verify_archive(archive_path, bundles.file_hash(archive_path, bundles.MAX_ARCHIVE)["digest"])

        checksums_path = package / "checksums.json"
        checksums = json.loads(checksums_path.read_bytes())
        checksums["package_format"] = bundles.FORMAT
        checksums_path.write_bytes(bundles.encoded(checksums))
        with self.assertRaisesRegex(ValueError, "unsupported OCI artifact"):
            bundles.verify_package(package, extract_to=self.root / "rejected")
        self.assertFalse((self.root / "rejected").exists())

    def self_consistent_archive(self, inputs):
        inputs = dict(inputs)
        metadata = bundles.rbac_metadata("0.0.0-fixture", inputs)
        inputs["dataset.json"] = bundles.encoded(metadata)
        files = [{"path": name, "bytes": len(data), "sha256": bundles.sha256(data)}
                 for name, data in sorted(inputs.items())]
        manifest = bundles.rbac_bundle_manifest(metadata, files, "a" * 40, "b" * 64)
        archive = self.root / "alternate.tar.gz"
        with archive.open("wb") as raw, gzip.GzipFile(fileobj=raw, filename="", mode="wb", mtime=0, compresslevel=9) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.USTAR_FORMAT) as tar:
                entries = [("bundle.json", bundles.encoded(manifest)), *sorted(inputs.items())]
                for name, content in entries:
                    tar.addfile(bundles.header(name, len(content)), io.BytesIO(content))
        return archive, bundles.file_hash(archive, bundles.MAX_ARCHIVE)["digest"]

    def test_self_consistent_alternate_policy_is_rejected(self):
        role = ROLE
        binding = BINDING
        for path, before, after in [
            (role, b"[repository/contents]", b"[product]"),
            (role, b"[read]", b"[write]"),
            (binding, b"name: demo-readers", b"name: alternate"),
        ]:
            inputs = dict(self.inputs)
            inputs[path] = inputs[path].replace(before, after)
            archive, checksum = self.self_consistent_archive(inputs)
            output = self.root / "rejected"
            with self.subTest(path=path, after=after), self.assertRaisesRegex(ValueError, "unsupported demo RBAC"):
                bundles.verify_archive(archive, checksum, extract_to=output)
            self.assertFalse(output.exists())

    def test_self_consistent_renamed_resource_is_rejected_before_extraction(self):
        for path in (ROLE, BINDING):
            inputs = dict(self.inputs)
            inputs["datasets/rbac-demo/renamed.yaml"] = inputs.pop(path)
            archive, checksum = self.self_consistent_archive(inputs)
            output = self.root / "rejected"
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "identity/path"):
                bundles.verify_archive(archive, checksum, extract_to=output)
            self.assertFalse(output.exists())

    def test_locked_dataset_build_and_dirty_inputs_rejected(self):
        output = self.root / "production"
        with patch.object(bundles.subprocess, "check_output", side_effect=[b"", "a" * 40]):
            identity = bundles.build_rbac(output)
        bundle = bundles.verify_package(output, identity["oci_manifest"]["digest"])
        self.assertEqual(bundle["dataset"]["name"], "demo-rbac")
        for path in (bundles.ROOT / "datasets/rbac-demo").glob("*.yaml"):
            self.assertEqual(path.read_bytes(), self.read_package_file(output, "datasets/rbac-demo/" + path.name))
        with patch.object(bundles.subprocess, "check_output", return_value=b" M datasets/rbac-demo.json\n"):
            with self.assertRaisesRegex(ValueError, "commit RBAC"):
                bundles.build_rbac(self.root / "dirty")
        stale = copy.deepcopy(rbac_demo.snapshot())
        stale["inventory"][0]["sha256"] = "0" * 64
        with patch.object(bundles.subprocess, "check_output", side_effect=[b"", "a" * 40]), \
                patch.object(rbac_demo, "snapshot", return_value=stale):
            with self.assertRaisesRegex(ValueError, "stale"):
                bundles.build_rbac(self.root / "stale")

    def test_v2_builder_uses_the_separate_versioned_source(self):
        output = self.root / "v2"
        with patch.object(bundles.subprocess, "check_output", side_effect=[b"", "a" * 40]):
            identity = bundles.build_rbac(output, bundles.V2_FORMAT)
        bundle = bundles.verify_package(output, identity["oci_manifest"]["digest"])
        self.assertEqual("0.2.0", bundle["dataset"]["version"])
        self.assertEqual(["system:group:demo-readers"], bundle["requirements"]["groups"])

    @staticmethod
    def read_package_file(package, name):
        with tarfile.open(package / "seed.tar.gz") as archive:
            return archive.extractfile(name).read()


if __name__ == "__main__":
    unittest.main()
