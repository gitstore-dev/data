#!/usr/bin/env python3
"""Build and verify data-only seed/v1 archives and OCI image layouts, offline."""
import argparse
import collections
import gzip
import hashlib
import io
import json
import posixpath
import re
import shutil
import subprocess
import tarfile
import tempfile
import zlib
from pathlib import Path

import yaml
from jsonschema.exceptions import ValidationError

import datasets
import taxonomy
from datasets import ROOT, encoded, require, sha256

FORMAT = "gitstore.seed/v1"
ARTIFACT = "application/vnd.gitstore.seed.v1"
LAYER = "application/vnd.gitstore.seed.v1.tar+gzip"
RBAC_FORMAT = "gitstore.rbac-seed/v1"
RBAC_ARTIFACT = "application/vnd.gitstore.rbac-seed.v1"
RBAC_LAYER = "application/vnd.gitstore.rbac-seed.v1.tar+gzip"
V2_FORMAT = "gitstore.seed/v2"
V2_ARTIFACT = "application/vnd.gitstore.seed.v2"
V2_LAYER = "application/vnd.gitstore.seed.v2.tar+gzip"
RBAC_API = "rbac.authorization.gitstore.dev/v1beta1"
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
OCI_INDEX = "application/vnd.oci.image.index.v1+json"
EMPTY = "application/vnd.oci.empty.v1+json"
REPOSITORY = "https://github.com/gitstore-dev/data"
API = "catalog.gitstore.dev/v1beta1"
CAPABILITY = "repository-scoped-namespace-inference"
MAX_FILES = 70_000
MAX_EXPANDED = 512 * 1024 * 1024
MAX_TAR = 640 * 1024 * 1024
MAX_ARCHIVE = 128 * 1024 * 1024
MAX_METADATA = 64 * 1024 * 1024
MAX_RESOURCE = 1024 * 1024
CHUNK = 64 * 1024
GZIP_HEADER = bytes.fromhex("1f8b08000000000002ff")


def keys(value, expected):
    require(isinstance(value, dict) and value.keys() == set(expected.split()),
            f"unexpected fields; expected {expected}")


def integer(value, maximum):
    require(type(value) is int and 0 <= value <= maximum, "invalid or excessive size/count")
    return value


def digest(value):
    require(isinstance(value, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", value), "invalid SHA-256 digest")
    return value


def json_value(content):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, f"duplicate JSON key: {key}")
            result[key] = value
        return result
    result = json.loads(content, object_pairs_hook=pairs,
                        parse_constant=lambda _: require(False, "non-finite JSON number"))
    require(encoded(result) == content, "noncanonical JSON")
    return result


def file_limit(name, generic=False):
    if name in {"bundle.json", "dataset.json"}:
        return MAX_METADATA
    if name in datasets.LICENSES:
        return CHUNK
    if isinstance(name, str) and re.fullmatch(r"datasets/rbac-demo/[a-z0-9][a-z0-9-]*\.ya?ml", name):
        return 64 * 1024
    if generic and isinstance(name, str) and re.fullmatch(
            r"resources/(?:[a-z0-9][a-z0-9-]*/)*[a-z0-9][a-z0-9-]*\.(?:md|yaml)", name):
        require(len(name.encode()) <= 100, "resource path too long")
        return MAX_RESOURCE if name.endswith(".md") else 64 * 1024
    require(isinstance(name, str) and re.fullmatch(r"categories/([a-z]{2})/([a-z0-9-]+)\.md", name),
            f"unsafe or unexpected path: {name}")
    vertical, identifier = name.split("/")[1:]
    require(identifier[:-3].split("-", 1)[0] == vertical, "category path/vertical mismatch")
    return MAX_RESOURCE


def file_hash(path, maximum):
    require(path.is_file() and not path.is_symlink(), f"not a regular file: {path}")
    require(path.stat().st_size <= maximum, f"oversized file: {path}")
    result, size = hashlib.sha256(), 0
    with path.open("rb") as source:
        while chunk := source.read(CHUNK):
            size += len(chunk)
            require(size <= maximum, "file grew beyond limit")
            result.update(chunk)
    return {"digest": "sha256:" + result.hexdigest(), "size": size}


def descriptor(content, media_type):
    return {"mediaType": media_type, "digest": "sha256:" + sha256(content), "size": len(content)}


def header(name, size):
    info = tarfile.TarInfo(name)
    info.size, info.mode = size, 0o644
    return info


def bundle_manifest(metadata, files, source_commit, lock_sha256):
    require(re.fullmatch(r"[0-9a-f]{40}", source_commit), "source commit must be a full Git SHA-1")
    require(re.fullmatch(r"[0-9a-f]{64}", lock_sha256), "invalid selection lock checksum")
    bundle = {
        "package_format": FORMAT,
        "dataset": {"name": "shopify-categories", "version": metadata["dataset_version"],
                    "selection": metadata["selection"], "metadata": "dataset.json"},
        "source": {"repository": REPOSITORY, "commit": source_commit, "taxonomy": metadata["source"]},
        "requirements": {"resource_apis": [API], "capabilities": metadata["compatibility"]["required_server_features"]},
        "resources": {key: metadata[key] for key in
                      ("resources", "roots", "manifest_bytes", "ordering", "inventory_sha256")},
        "provenance": {"selection_lock_sha256": lock_sha256, "compatibility": metadata["compatibility"]},
        "licenses": list(datasets.LICENSES), "files": files,
        "file_count": len(files) + 1, "expanded_bytes": 0,
    }
    # Account for the manifest itself without a self-referential checksum.
    for _ in range(10):
        size = sum(item["bytes"] for item in files) + len(encoded(bundle))
        if size == bundle["expanded_bytes"]:
            return bundle
        bundle["expanded_bytes"] = size
    raise ValueError("expanded-size accounting did not converge")


def rbac_bundle_manifest(metadata, files, source_commit, lock_sha256):
    require(re.fullmatch(r"[0-9a-f]{40}", source_commit), "source commit must be a full Git SHA-1")
    require(re.fullmatch(r"[0-9a-f]{64}", lock_sha256), "invalid dataset lock checksum")
    bundle = {
        "package_format": RBAC_FORMAT,
        "dataset": {"name": "demo-rbac", "version": metadata["dataset_version"],
                    "selection": "demo-rbac", "metadata": "dataset.json"},
        "source": {"repository": REPOSITORY, "commit": source_commit},
        "requirements": {"resource_apis": [RBAC_API], "capabilities": []},
        "resources": {key: metadata[key] for key in ("resources", "manifest_bytes", "inventory_sha256")},
        "provenance": {"dataset_lock_sha256": lock_sha256},
        "licenses": ["LICENSE"], "files": files,
        "file_count": len(files) + 1, "expanded_bytes": 0,
    }
    for _ in range(10):
        size = sum(item["bytes"] for item in files) + len(encoded(bundle))
        if size == bundle["expanded_bytes"]:
            return bundle
        bundle["expanded_bytes"] = size
    raise ValueError("expanded-size accounting did not converge")


def rbac_metadata(version, inputs):
    records = []
    for path, source in sorted(inputs.items()):
        if not path.startswith("datasets/rbac-demo/"):
            continue
        content = source.read_bytes() if isinstance(source, Path) else source
        document = yaml.safe_load(content)
        records.append({"path": path, "kind": document["kind"], "name": document["metadata"]["name"],
                        "bytes": len(content), "sha256": sha256(content)})
    return {"format_version": 1, "dataset_version": version, "selection": "demo-rbac",
            "resources": len(records), "manifest_bytes": sum(item["bytes"] for item in records),
            "inventory_sha256": sha256(encoded(records)), "inventory": records}


def oci_manifest(bundle, archive):
    artifact, layer = media_types(bundle["package_format"])
    return {
        "schemaVersion": 2, "mediaType": OCI_MANIFEST, "artifactType": artifact,
        "config": descriptor(b"{}", EMPTY),
        "layers": [{"mediaType": layer, **archive,
                    "annotations": {"org.opencontainers.image.title": "seed.tar.gz"}}],
        "annotations": {"org.opencontainers.image.source": REPOSITORY,
                        "org.opencontainers.image.revision": bundle["source"]["commit"],
                        "org.opencontainers.image.version": bundle["dataset"]["version"],
                        "org.opencontainers.image.licenses": "MIT",
                        "dev.gitstore.seed.selection": bundle["dataset"]["selection"]},
    }


def media_types(package_format):
    require(package_format in (FORMAT, RBAC_FORMAT, V2_FORMAT), "unsupported package format")
    return {FORMAT: (ARTIFACT, LAYER), RBAC_FORMAT: (RBAC_ARTIFACT, RBAC_LAYER),
            V2_FORMAT: (V2_ARTIFACT, V2_LAYER)}[package_format]


def output_path(output):
    output = output.resolve()
    require(not output.exists(), f"output already exists: {output}")
    require(not output.is_relative_to(ROOT) or output.is_relative_to(ROOT / "dist"),
            "repository outputs must be under dist/")
    output.parent.mkdir(parents=True, exist_ok=True)
    return output


def write_package(output, metadata, inputs, source_commit, lock_sha256, package_format=FORMAT, v2_context=None):
    """Package an exact mapping of allowed paths to bytes or local source Paths."""
    output = output_path(output)
    inputs = dict(inputs, **{"dataset.json": encoded(metadata)})
    files = []
    for name, content in sorted(inputs.items()):
        maximum = file_limit(name, package_format == V2_FORMAT)
        if isinstance(content, Path):
            item = file_hash(content, maximum)
        else:
            require(len(content) <= maximum, "oversized content")
            item = {"digest": "sha256:" + sha256(content), "size": len(content)}
        files.append({"path": name, "bytes": item["size"], "sha256": item["digest"][7:]})
    artifact, layer = media_types(package_format)
    if package_format == V2_FORMAT:
        import seed_v2
        bundle = seed_v2.manifest(metadata, files, source_commit, lock_sha256, v2_context)
    else:
        bundle = (rbac_bundle_manifest if package_format == RBAC_FORMAT else bundle_manifest)(
            metadata, files, source_commit, lock_sha256)
    require(bundle["file_count"] <= MAX_FILES and bundle["expanded_bytes"] <= MAX_EXPANDED, "bundle exceeds limits")
    with tempfile.TemporaryDirectory(prefix=".seed-package-", dir=output.parent) as temporary:
        staging = Path(temporary) / "package"
        staging.mkdir()
        archive = staging / "seed.tar.gz"
        with archive.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw,
                                                     compresslevel=9, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.USTAR_FORMAT) as tar:
                content = encoded(bundle)
                tar.addfile(header("bundle.json", len(content)), io.BytesIO(content))
                for item in files:
                    content = inputs[item["path"]]
                    content = content.read_bytes() if isinstance(content, Path) else content
                    require(len(content) == item["bytes"] and sha256(content) == item["sha256"], "input changed while packaging")
                    tar.addfile(header(item["path"], len(content)), io.BytesIO(content))
        archive_info = file_hash(archive, MAX_ARCHIVE)
        # Full verification before exposing a completed package.
        verify_archive(archive, archive_info["digest"])
        manifest_bytes = encoded(oci_manifest(bundle, archive_info))
        manifest_info = descriptor(manifest_bytes, OCI_MANIFEST)
        blobs = staging / "blobs/sha256"
        blobs.mkdir(parents=True)
        (blobs / sha256(b"{}")).write_bytes(b"{}")
        (blobs / sha256(manifest_bytes)).write_bytes(manifest_bytes)
        shutil.copyfile(archive, blobs / archive_info["digest"][7:])
        (staging / "manifest.json").write_bytes(manifest_bytes)
        (staging / "oci-layout").write_bytes(encoded({"imageLayoutVersion": "1.0.0"}))
        index = {"schemaVersion": 2, "mediaType": OCI_INDEX, "manifests": [{
            **manifest_info, "artifactType": artifact, "annotations": {
                "org.opencontainers.image.ref.name": bundle["dataset"]["version"] + "-" + bundle["dataset"]["selection"]}}]}
        (staging / "index.json").write_bytes(encoded(index))
        (staging / "checksums.json").write_bytes(encoded({
            "package_format": package_format, "archive": {"mediaType": layer, **archive_info},
            "oci_manifest": manifest_info}))
        staging.rename(output)
    return {"archive": archive_info, "oci_manifest": manifest_info}


def decompress(archive, destination):
    decoder = zlib.decompressobj(31)
    total = 0
    with archive.open("rb") as source:
        require(source.read(10) == GZIP_HEADER, "noncanonical gzip header")
        source.seek(0)
        while compressed := source.read(CHUNK):
            require(not decoder.eof, "trailing gzip member or data")
            while compressed:
                chunk = decoder.decompress(compressed, CHUNK)
                total += len(chunk)
                require(total <= MAX_TAR, "tar expansion exceeds limit")
                destination.write(chunk)
                require(not decoder.unused_data, "trailing gzip member or data")
                compressed = decoder.unconsumed_tail
    require(decoder.eof, "truncated gzip")
    destination.seek(0)
    return total


def check_requirements(bundle, capabilities=None, resource_apis=None):
    require(bundle["package_format"] in (FORMAT, RBAC_FORMAT), "unsupported package format")
    requirements = bundle["requirements"]
    keys(requirements, "resource_apis capabilities")
    is_rbac = bundle["package_format"] == RBAC_FORMAT
    require(requirements["resource_apis"] == [RBAC_API if is_rbac else API], "unsupported resource API")
    caps = requirements["capabilities"]
    require(isinstance(caps, list) and all(isinstance(c, str) and c for c in caps)
            and len(set(caps)) == len(caps)
            and (caps == [] if is_rbac else CAPABILITY in caps), "invalid required capabilities")
    if is_rbac and capabilities is None and resource_apis is not None:
        capabilities = []
    require((capabilities is None) == (resource_apis is None), "supply both target capabilities and resource APIs")
    if capabilities is not None:
        require(set(caps) <= set(capabilities), "target lacks required capabilities")
        require(set(requirements["resource_apis"]) <= set(resource_apis), "target lacks required resource APIs")


def validate_manifest(bundle, content, capabilities, resource_apis):
    if bundle.get("package_format") == V2_FORMAT:
        import seed_v2
        return seed_v2.validate_manifest(bundle, content, capabilities, resource_apis)
    keys(bundle, "package_format dataset source requirements resources provenance licenses files file_count expanded_bytes")
    check_requirements(bundle, capabilities, resource_apis)
    is_rbac = bundle["package_format"] == RBAC_FORMAT
    keys(bundle["resources"], "resources manifest_bytes inventory_sha256" if is_rbac else "resources roots manifest_bytes ordering inventory_sha256")
    integer(bundle["resources"]["resources"], MAX_FILES)
    if not is_rbac:
        integer(bundle["resources"]["roots"], MAX_FILES)
    integer(bundle["resources"]["manifest_bytes"], MAX_EXPANDED)
    digest("sha256:" + bundle["resources"]["inventory_sha256"])
    keys(bundle["dataset"], "name version selection metadata")
    require(bundle["dataset"]["name"] == ("demo-rbac" if is_rbac else "shopify-categories")
            and bundle["dataset"]["metadata"] == "dataset.json", "unsupported dataset")
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.-]+)?", bundle["dataset"]["version"]), "invalid dataset version")
    require(re.fullmatch(r"[a-z][a-z0-9-]{0,62}", bundle["dataset"]["selection"]), "invalid selection")
    if is_rbac:
        require(bundle["dataset"]["selection"] == "demo-rbac", "unsupported RBAC selection")
    keys(bundle["source"], "repository commit" if is_rbac else "repository commit taxonomy")
    require(bundle["source"]["repository"] == REPOSITORY and re.fullmatch(r"[0-9a-f]{40}", bundle["source"]["commit"]), "invalid source provenance")
    licenses = ["LICENSE"] if is_rbac else list(datasets.LICENSES)
    require(bundle["licenses"] == licenses, "required license notices missing")
    integer(bundle["file_count"], MAX_FILES)
    integer(bundle["expanded_bytes"], MAX_EXPANDED)
    require(isinstance(bundle["files"], list) and len(bundle["files"]) + 1 == bundle["file_count"], "file count mismatch")
    expected, expanded = {}, len(content)
    for item in bundle["files"]:
        keys(item, "path bytes sha256")
        name = item["path"]
        require(name != "bundle.json" and name not in expected, "duplicate or self-referential inventory path")
        integer(item["bytes"], file_limit(name))
        digest("sha256:" + item["sha256"])
        expected[name] = item
        expanded += item["bytes"]
    require(list(expected) == sorted(expected), "file inventory is not sorted")
    require(expanded == bundle["expanded_bytes"], "expanded size mismatch")
    require({"dataset.json", *licenses} <= expected.keys(), "metadata or licenses missing")
    return expected


def verify_rbac_resources(metadata, bundle, actual, read_document):
    keys(bundle["provenance"], "dataset_lock_sha256")
    digest("sha256:" + bundle["provenance"]["dataset_lock_sha256"])
    keys(metadata, "format_version dataset_version selection resources manifest_bytes inventory_sha256 inventory")
    require(type(metadata["format_version"]) is int and metadata["format_version"] == 1, "unsupported RBAC metadata version")
    require(metadata["dataset_version"] == bundle["dataset"]["version"]
            and metadata["selection"] == "demo-rbac", "dataset identity mismatch")
    require({key: metadata[key] for key in bundle["resources"]} == bundle["resources"], "resource summary mismatch")
    records = metadata["inventory"]
    require(isinstance(records, list) and records and len(records) == metadata["resources"], "resource count mismatch")
    require(sha256(encoded(records)) == metadata["inventory_sha256"], "resource inventory checksum mismatch")
    paths, identities, references = set(), set(), []
    for record in records:
        keys(record, "path kind name bytes sha256")
        path, kind, name = record["path"], record["kind"], record["name"]
        require(path.startswith("datasets/rbac-demo/") and path in actual and path not in paths, "invalid RBAC resource path")
        require(kind in ("Role", "RoleBinding")
                and isinstance(name, str) and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", name),
                "invalid RBAC resource identity")
        require((kind, name, path) in {
            ("Role", "demo-repository-reader", "datasets/rbac-demo/demo-repository-reader.yaml"),
            ("RoleBinding", "demo-repository-reader-binding", "datasets/rbac-demo/demo-repository-reader-binding.yaml"),
        }, "invalid demo RBAC resource identity/path")
        require((kind, name) not in identities, "duplicate RBAC resource identity")
        require({key: record[key] for key in ("bytes", "sha256")} ==
                {key: actual[path][key] for key in ("bytes", "sha256")}, "resource file checksum mismatch")
        document, body = read_document(path)
        keys(document, "apiVersion kind metadata spec")
        require(document["apiVersion"] == RBAC_API and document["kind"] == kind, "invalid RBAC resource kind/API")
        keys(document["metadata"], "name")
        require(document["metadata"]["name"] == name and not body.strip(), "invalid RBAC resource metadata/body")
        spec = document["spec"]
        if kind == "Role":
            keys(spec, "rules")
            require(name == "demo-repository-reader"
                    and spec["rules"] == [{"resources": ["repository/contents"], "verbs": ["read"]}],
                    "unsupported demo RBAC role")
            require(isinstance(spec["rules"], list) and 0 < len(spec["rules"]) <= 100, "invalid RBAC rules")
            for rule in spec["rules"]:
                keys(rule, "resources verbs")
                for field in ("resources", "verbs"):
                    require(isinstance(rule[field], list) and rule[field]
                            and len(rule[field]) <= (128 if field == "resources" else 32)
                            and all(isinstance(value, str) and len(value) <= 256
                                    and re.fullmatch(r"\*|[A-Za-z][A-Za-z0-9]*(?:/[a-z][a-z-]*)?"
                                                     if field == "resources" else r"\*|[a-z][a-z-]*", value)
                                    for value in rule[field]),
                            "invalid RBAC rule")
        else:
            keys(spec, "roleRef subjects")
            require(name == "demo-repository-reader-binding"
                    and spec["roleRef"] == {"kind": "Role", "name": "demo-repository-reader"}
                    and spec["subjects"] == [{"kind": "Group", "name": "demo-readers"}],
                    "unsupported demo RBAC binding")
            keys(spec["roleRef"], "kind name")
            require(spec["roleRef"]["kind"] == "Role" and isinstance(spec["roleRef"]["name"], str),
                    "invalid RBAC role reference")
            references.append(("Role", spec["roleRef"]["name"]))
            require(isinstance(spec["subjects"], list) and 0 < len(spec["subjects"]) <= 1000, "invalid RBAC subjects")
            for subject in spec["subjects"]:
                keys(subject, "kind name")
                require(subject["kind"] == "Group" and isinstance(subject["name"], str)
                        and subject["name"].strip(), "invalid RBAC subject")
        paths.add(path)
        identities.add((kind, name))
    require([r["path"] for r in records] == sorted(paths), "noncanonical RBAC inventory order")
    require(metadata["manifest_bytes"] == sum(r["bytes"] for r in records), "resource accounting mismatch")
    require(identities == {("Role", "demo-repository-reader"),
                           ("RoleBinding", "demo-repository-reader-binding")},
            "incomplete demo RBAC resources")
    require(set(references) <= identities, "missing RBAC role reference")
    require(paths | {"dataset.json", "LICENSE"} == set(actual), "unexpected payload content")


def verify_resources(metadata, bundle, actual, read_document):
    from jsonschema import Draft202012Validator
    compatibility = bundle["provenance"]["compatibility"]
    keys(bundle["provenance"], "compatibility selection_lock_sha256")
    digest("sha256:" + bundle["provenance"]["selection_lock_sha256"])
    schema = (ROOT / "schemas/category.schema.json").read_bytes()
    require(sha256(schema) == compatibility["schema_sha256"], "unsupported category schema")
    validator = Draft202012Validator(json.loads(schema))
    keys(metadata, "format_version dataset_version ordering dependency_closure source compatibility licenses selection resources roots verticals manifest_bytes ids_sha256 inventory_sha256 rationale inventory")
    require(type(metadata["format_version"]) is int and metadata["format_version"] == 1, "unsupported dataset metadata version")
    require(metadata["compatibility"] == compatibility, "compatibility metadata mismatch")
    require(compatibility["resource_api_version"] == API and compatibility["resource_kind"] == "CategoryTaxonomy"
            and compatibility["required_server_features"] == bundle["requirements"]["capabilities"], "inconsistent resource requirements")
    require(metadata["source"] == bundle["source"]["taxonomy"], "taxonomy provenance mismatch")
    require(metadata["source"]["locale"] == "en" and metadata["source"]["version"] == "2026-11", "unsupported taxonomy source")
    require(metadata["dataset_version"] == bundle["dataset"]["version"] and metadata["selection"] == bundle["dataset"]["selection"], "dataset identity mismatch")
    require({key: metadata[key] for key in bundle["resources"]} == bundle["resources"], "resource summary mismatch")
    records = metadata["inventory"]
    require(isinstance(records, list) and len(records) == metadata["resources"] and records, "resource count mismatch")
    require(sha256(encoded(records)) == metadata["inventory_sha256"], "resource inventory checksum mismatch")
    require(sha256(("\n".join(r["id"] for r in records) + "\n").encode()) == metadata["ids_sha256"], "membership checksum mismatch")
    names, paths, depths, order, verticals = set(), set(), {}, [], collections.Counter()
    size, roots = 0, 0
    available = set(actual)
    for record in records:
        keys(record, "id name title path parent bytes sha256")
        name, path, parent = record["name"], record["path"], record["parent"]
        require(path == f"categories/{record['id'].split('-', 1)[0]}/{record['id']}.md" and name == "shopify-" + record["id"], "resource identity/path mismatch")
        require(path in actual and name not in names and path not in paths, "missing or duplicate resource")
        require(parent is None or parent in names, "missing parent, cycle, or incorrect dependency order")
        require({key: record[key] for key in ("bytes", "sha256")} ==
                {key: actual[path][key] for key in ("bytes", "sha256")}, "resource file checksum mismatch")
        document, body = read_document(path)
        validator.validate(document)
        require(document["apiVersion"] == API and document["kind"] == "CategoryTaxonomy", "invalid resource kind/API")
        require(set(document["metadata"]) == {"name", "annotations"} and document["metadata"]["name"] == name, "unexpected metadata or namespace")
        require(set(document["spec"]) == ({"title", "parentRef"} if parent else {"title"}) and document["spec"]["title"] == record["title"], "unexpected spec, media or title")
        if parent:
            require(document["spec"]["parentRef"] == {"apiVersion": API, "kind": "CategoryTaxonomy", "name": parent}, "invalid parent reference or namespace")
        require(document["metadata"]["annotations"]["taxonomy.shopify.com/id"] == "gid://shopify/TaxonomyCategory/" + record["id"]
                and document["metadata"]["annotations"]["taxonomy.shopify.com/version"] == metadata["source"]["version"], "source annotation mismatch")
        require(body.strip().startswith("# " + taxonomy.escaped(record["title"])) and "## Source" in body, "missing description/attribution")
        for target in re.findall(r"\]\(([^)]+)\)", body):
            if "://" not in target:
                require(posixpath.normpath(posixpath.join(posixpath.dirname(path), target)) in available, "broken local navigation")
        depths[name] = depths[parent] + 1 if parent else 0
        order.append((depths[name], record["id"]))
        names.add(name)
        paths.add(path)
        verticals[record["id"].split("-", 1)[0]] += 1
        size += record["bytes"]
        roots += parent is None
    require(order == sorted(order) and metadata["ordering"] == datasets.ORDER, "noncanonical dependency ordering")
    require(metadata["roots"] == roots and metadata["manifest_bytes"] == size and metadata["verticals"] == dict(verticals), "resource accounting mismatch")
    require(paths | {"dataset.json", *datasets.LICENSES} == available, "unexpected payload content")
    require(metadata["licenses"] == [actual[name] for name in datasets.LICENSES], "license inventory mismatch")
    for name in datasets.LICENSES:
        require(actual[name]["bytes"] > 0, "empty license")


def verify_archive(archive, expected_digest, extract_to=None, capabilities=None, resource_apis=None):
    """Verify before extraction; never use extractall or follow archive paths/links."""
    archive_info = file_hash(archive, MAX_ARCHIVE)
    require(archive_info["digest"] == digest(expected_digest), "archive digest mismatch")
    output = output_path(extract_to) if extract_to is not None else None
    with tempfile.TemporaryFile() as raw:
        tar_size = decompress(archive, raw)
        actual, offsets = {}, {}
        bundle, expected, metadata, expanded = None, None, None, 0
        while True:
            block = raw.read(512)
            require(len(block) == 512, "truncated tar header/footer")
            if not block.strip(b"\0"):
                footer = 512
                while chunk := raw.read(CHUNK):
                    require(not chunk.strip(b"\0"), "nonzero trailing tar data")
                    footer += len(chunk)
                expected_size = ((raw.tell() - footer + 1024 + 10239) // 10240) * 10240
                require(footer >= 1024 and tar_size == expected_size, "noncanonical tar footer")
                break
            info = tarfile.TarInfo.frombuf(block, "ascii", "strict")
            name = info.name
            integer(info.size, file_limit(name, bundle is not None and bundle["package_format"] == V2_FORMAT))
            require(block == header(name, info.size).tobuf(format=tarfile.USTAR_FORMAT), "unsafe or noncanonical tar entry")
            require(name not in actual and len(actual) < MAX_FILES, "duplicate tar entry or too many files")
            offset = raw.tell()
            content = raw.read(info.size)
            require(len(content) == info.size, "truncated tar content")
            padding = raw.read(-info.size % 512)
            require(len(padding) == -info.size % 512 and not padding.strip(b"\0"), "invalid tar padding")
            expanded += info.size
            require(expanded <= MAX_EXPANDED, "expanded content exceeds limit")
            if bundle is None:
                require(name == "bundle.json", "bundle.json must be first")
                bundle = json_value(content)
                expected = validate_manifest(bundle, content, capabilities, resource_apis)
                continue
            require(name in expected, "unexpected tar entry")
            item = {"path": name, "bytes": info.size, "sha256": sha256(content)}
            require(item == expected[name], "payload checksum/size mismatch")
            actual[name], offsets[name] = item, (offset, info.size)
            if name == "dataset.json":
                metadata = json_value(content)
            elif name in datasets.LICENSES:
                text = content.decode("utf-8")
                require(all(c.isprintable() or c in "\n\r\t" for c in text)
                        and "Permission is hereby granted" in text and "THE SOFTWARE IS PROVIDED" in text,
                        "invalid MIT license notice")
        require(bundle is not None and metadata is not None and actual.keys() == expected.keys(), "incomplete payload")
        require(list(actual) == list(expected), "noncanonical archive order")
        require(len(actual) + 1 == bundle["file_count"] and expanded == bundle["expanded_bytes"], "payload accounting mismatch")
        class UniqueLoader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
            pass

        def unique_mapping(loader, node):
            result = {}
            for key_node, value_node in node.value:
                key = loader.construct_object(key_node)
                require(isinstance(key, str) and key not in result, "duplicate or non-string YAML key")
                result[key] = loader.construct_object(value_node)
            return result

        UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)

        def read_document(path):
            offset, size = offsets[path]
            raw.seek(offset)
            text = raw.read(size).decode("utf-8")
            if bundle["package_format"] == RBAC_FORMAT or (bundle["package_format"] == V2_FORMAT and path.endswith(".yaml")):
                return yaml.load(text, Loader=UniqueLoader), ""
            require(text.startswith("---\n") and len(parts := text.split("---\n", 2)) == 3, "invalid resource frontmatter")
            return yaml.load(parts[1], Loader=UniqueLoader), parts[2]

        if bundle["package_format"] == V2_FORMAT:
            import seed_v2
            seed_v2.verify_resources(metadata, bundle, actual, read_document)
        else:
            (verify_rbac_resources if bundle["package_format"] == RBAC_FORMAT else verify_resources)(
                metadata, bundle, actual, read_document)
        if output is not None:
            with tempfile.TemporaryDirectory(prefix=".seed-extract-", dir=output.parent) as temporary:
                staging = Path(temporary) / "payload"
                staging.mkdir()
                (staging / "bundle.json").write_bytes(encoded(bundle))
                for name, (offset, size) in offsets.items():
                    target = staging / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    raw.seek(offset)
                    target.write_bytes(raw.read(size))
                staging.rename(output)
    return bundle


def verify_package(package, expected_oci=None, **kwargs):
    # Verify the entire OCI envelope before allowing even inspection extraction.
    extract_to = kwargs.pop("extract_to", None)
    def read(name):
        path = package / name
        require(not any(p.is_symlink() for p in [path, *path.parents] if p != package.parent), "layout contains symlink")
        file_hash(path, MAX_METADATA)
        return path.read_bytes()
    require(json_value(read("oci-layout")) == {"imageLayoutVersion": "1.0.0"}, "unsupported OCI layout")
    checksums = json_value(read("checksums.json"))
    keys(checksums, "package_format archive oci_manifest")
    artifact, layer = media_types(checksums["package_format"])
    manifest_bytes = read("manifest.json")
    manifest_info = descriptor(manifest_bytes, OCI_MANIFEST)
    require(checksums["oci_manifest"] == manifest_info, "OCI manifest checksum mismatch")
    if expected_oci is not None:
        require(manifest_info["digest"] == digest(expected_oci), "OCI manifest digest mismatch")
    manifest = json_value(manifest_bytes)
    require(isinstance(manifest, dict) and manifest.get("artifactType") == artifact and manifest.get("mediaType") == OCI_MANIFEST,
            "unsupported OCI artifact/media type")
    archive_info = file_hash(package / "seed.tar.gz", MAX_ARCHIVE)
    require(checksums["archive"] == {"mediaType": layer, **archive_info}, "archive descriptor mismatch")
    bundle = verify_archive(package / "seed.tar.gz", archive_info["digest"], **kwargs)
    require(bundle["package_format"] == checksums["package_format"], "package format mismatch")
    require(manifest == oci_manifest(bundle, archive_info), "OCI metadata/layer/config mismatch")
    require(read("blobs/sha256/" + manifest_info["digest"][7:]) == manifest_bytes, "OCI manifest blob mismatch")
    require(read("blobs/sha256/" + sha256(b"{}")) == b"{}", "OCI empty config mismatch")
    archive_blob = package / "blobs/sha256" / archive_info["digest"][7:]
    require(file_hash(archive_blob, MAX_ARCHIVE) == archive_info, "OCI archive blob mismatch")
    index = {"schemaVersion": 2, "mediaType": OCI_INDEX, "manifests": [{
        **manifest_info, "artifactType": artifact, "annotations": {
            "org.opencontainers.image.ref.name": bundle["dataset"]["version"] + "-" + bundle["dataset"]["selection"]}}]}
    require(json_value(read("index.json")) == index, "OCI index mismatch")
    expected = {"oci-layout", "index.json", "checksums.json", "manifest.json", "seed.tar.gz",
                "blobs/sha256/" + manifest_info["digest"][7:], "blobs/sha256/" + sha256(b"{}"),
                "blobs/sha256/" + archive_info["digest"][7:]}
    found, directories = set(), set()
    for path in package.rglob("*"):
        require(not path.is_symlink(), "layout contains symlink")
        name = path.relative_to(package).as_posix()
        if path.is_dir():
            directories.add(name)
        else:
            require(path.is_file(), "layout contains non-regular file")
            found.add(name)
    require(found == expected and directories == {"blobs", "blobs/sha256"}, "unexpected layout content")
    if extract_to is not None:
        verify_archive(package / "seed.tar.gz", archive_info["digest"], extract_to=extract_to, **kwargs)
    return bundle


def build(selection, output, package_format=FORMAT):
    # Source provenance must describe committed inputs, including selection locks.
    paths = ["categories", "upstream", "editorial", "schemas", "datasets", "tools", "requirements.txt", "source.lock.json", *datasets.LICENSES]
    status = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=all", "--", *paths], cwd=ROOT)
    require(not status.strip(), "commit canonical, selection and builder inputs before building")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    taxonomy.validate()
    current, inventories = datasets.snapshot()
    datasets.verify_lock(current)
    records = inventories[selection]
    metadata = datasets.export_metadata(selection, current, records)
    inputs = {item["path"]: ROOT / item["path"] for item in [*records, *current["licenses"]]}
    lock = sha256((ROOT / "datasets/selections.lock.json").read_bytes())
    if package_format == V2_FORMAT:
        import seed_v2
        return seed_v2.build(output, metadata, inputs, revision, lock, rbac=False)
    return write_package(output, metadata, inputs, revision, lock)


def build_rbac(output, package_format=RBAC_FORMAT):
    if package_format == V2_FORMAT:
        import rbac_demo_v2
        import seed_v2

        paths = ["resources/access", "datasets/rbac-demo-v2.json", "datasets/rbac-demo-v2.lock.json",
                 "tools/bundles.py", "tools/rbac_demo_v2.py", "tools/seed_v2.py",
                 "tools/datasets.py", "tools/taxonomy.py", "schemas/category.schema.json",
                 "requirements.txt", "LICENSE"]
        status = subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=all", "--", *paths], cwd=ROOT
        )
        require(not status.strip(), "commit RBAC v2 dataset and builder inputs before building")
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
        lock_path = ROOT / rbac_demo_v2.LOCK_PATH
        lock_sha256 = sha256(lock_path.read_bytes())
        current = rbac_demo_v2.snapshot()
        rbac_demo_v2.verify_lock(current)
        require(sha256(lock_path.read_bytes()) == lock_sha256,
                "RBAC v2 lock changed during validation")
        for item in current["inventory"]:
            actual = file_hash(ROOT / item["path"], MAX_METADATA)
            require(actual == {"digest": "sha256:" + item["sha256"], "size": item["bytes"]},
                    "RBAC v2 inputs changed after lock validation")
        inputs = {item["path"]: ROOT / item["path"] for item in current["resources"]}
        inputs["LICENSE"] = ROOT / "LICENSE"
        metadata = rbac_demo_v2.metadata()
        return seed_v2.build(output, metadata, inputs, revision, lock_sha256, rbac=True)

    import rbac_demo

    paths = ["datasets/rbac-demo", "datasets/rbac-demo.json", "datasets/rbac-demo.lock.json",
             "tools/bundles.py", "tools/rbac_demo.py", "tools/datasets.py", "tools/taxonomy.py",
             "requirements.txt", "LICENSE"]
    status = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=all", "--", *paths], cwd=ROOT)
    require(not status.strip(), "commit RBAC dataset and builder inputs before building")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    lock_path = ROOT / "datasets/rbac-demo.lock.json"
    lock_sha256 = sha256(lock_path.read_bytes())
    current = rbac_demo.snapshot()
    rbac_demo.verify_lock(current)
    require(sha256(lock_path.read_bytes()) == lock_sha256, "RBAC lock changed during validation")
    for item in current["inventory"]:
        actual = file_hash(ROOT / item["path"], MAX_METADATA)
        require(actual == {"digest": "sha256:" + item["sha256"], "size": item["bytes"]},
                "RBAC inputs changed after lock validation")
    inputs = {item["path"]: ROOT / item["path"] for item in current["resources"]}
    inputs["LICENSE"] = ROOT / "LICENSE"
    metadata = rbac_metadata(current["dataset_version"], inputs)
    require([{key: item[key] for key in ("path", "bytes", "sha256")} for item in metadata["inventory"]]
            == [{key: item[key] for key in ("path", "bytes", "sha256")} for item in current["inventory"]
                if item["path"] in inputs],
            "RBAC inputs changed after lock validation")
    return write_package(output, metadata, inputs, revision, lock_sha256, package_format=RBAC_FORMAT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    builder = commands.add_parser("build")
    builder.add_argument("--dataset", choices=("shopify-categories", "demo-rbac"), default="shopify-categories")
    builder.add_argument("--selection", choices=("starter", "full"))
    builder.add_argument("--format", choices=("v1", "v2"), default="v1")
    builder.add_argument("--output", type=Path, required=True)
    verifier = commands.add_parser("verify")
    sources = verifier.add_mutually_exclusive_group(required=True)
    sources.add_argument("--package", type=Path)
    sources.add_argument("--archive", type=Path)
    verifier.add_argument("--archive-digest")
    verifier.add_argument("--oci-digest")
    verifier.add_argument("--extract-to", type=Path)
    verifier.add_argument("--target-capability", action="append")
    verifier.add_argument("--target-api", action="append")
    args = parser.parse_args()
    try:
        if args.command == "build":
            if args.dataset == "demo-rbac":
                require(args.selection is None, "RBAC dataset does not have category selections")
                result = build_rbac(args.output, V2_FORMAT if args.format == "v2" else RBAC_FORMAT)
            else:
                result = build(args.selection or "starter", args.output, V2_FORMAT if args.format == "v2" else FORMAT)
            print(encoded(result).decode(), end="")
        else:
            kwargs = dict(extract_to=args.extract_to, capabilities=args.target_capability, resource_apis=args.target_api)
            if args.package is not None:
                require(args.archive_digest is None, "archive digest is for archive verification")
                bundle = verify_package(args.package, args.oci_digest, **kwargs)
            else:
                require(args.archive_digest is not None and args.oci_digest is None, "archive verification requires an archive digest, not an OCI digest")
                bundle = verify_archive(args.archive, args.archive_digest, **kwargs)
            print(f"PASS: {bundle['dataset']['selection']}; {bundle['resources']['resources']} resources; integrity verified offline")
    except (ValueError, AssertionError, KeyError, TypeError, OSError, EOFError, UnicodeError,
            RecursionError, tarfile.TarError, zlib.error, yaml.YAMLError, ValidationError) as error:
        parser.exit(1, f"ERROR: {error}\n")


if __name__ == "__main__":
    main()
