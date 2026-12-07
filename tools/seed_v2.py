"""Shared, data-only seed v2 envelope and supported resource profiles."""
import json
import re
import unicodedata

import yaml
from jsonschema import Draft202012Validator

import bundles as b

NAME = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
SUPPORTED = {(b.API, "CategoryTaxonomy"), (b.RBAC_API, "Role"), (b.RBAC_API, "RoleBinding")}


def valid_group_name(value):
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        if len(value.encode("utf-8")) > 256:
            return False
    except UnicodeEncodeError:
        return False
    return not any(unicodedata.category(char) == "Cc" for char in value)


def build(output, old, inputs, commit, lock, rbac):
    records = old["inventory"]
    paths = {(r.get("kind", "CategoryTaxonomy"), r["name"]): r["path"] for r in records}
    inventory = []
    groups = set()
    ordered = sorted(records, key=lambda r: (r["kind"] == "RoleBinding", r["path"])) if rbac else records
    for r in ordered:
        kind = r.get("kind", "CategoryTaxonomy")
        deps = []
        if rbac and kind == "RoleBinding":
            content = inputs[r["path"]]
            document = yaml.safe_load(content.read_bytes() if hasattr(content, "read_bytes") else content)
            deps = [paths[("Role", document["spec"]["roleRef"]["name"])]]
            groups.update(s["name"] for s in document["spec"]["subjects"])
        elif not rbac and r["parent"]:
            deps = [paths[("CategoryTaxonomy", r["parent"])]]
        inventory.append({"path": r["path"], "apiVersion": b.RBAC_API if rbac else b.API,
                          "kind": kind, "name": r["name"], "bytes": r["bytes"],
                          "sha256": r["sha256"], "depends_on": deps})
    metadata = {"format_version": 2, "dataset_version": old["dataset_version"],
                "selection": "demo" if rbac else old["selection"], "inventory": inventory}
    context = {"name": "demo-rbac" if rbac else "shopify-categories",
               "licenses": ["LICENSE"] if rbac else list(b.datasets.LICENSES),
               "groups": sorted(groups)}
    return b.write_package(output, metadata, inputs, commit, lock, b.V2_FORMAT, context)


def manifest(metadata, files, commit, lock, context):
    b.require(isinstance(context, dict), "v2 context required")
    b.keys(context, "name licenses groups")
    b.require(re.fullmatch(r"[0-9a-f]{40}", commit) and re.fullmatch(r"[0-9a-f]{64}", lock),
              "invalid source or lock checksum")
    inventory = metadata["inventory"]
    apis = sorted({r["apiVersion"] for r in inventory})
    bundle = {
        "package_format": b.V2_FORMAT,
        "dataset": {"name": context["name"], "version": metadata["dataset_version"],
                    "selection": metadata["selection"], "metadata": "dataset.json"},
        "source": {"repository": b.REPOSITORY, "commit": commit},
        "requirements": {"resource_apis": apis,
                         "capabilities": [b.CAPABILITY] if b.API in apis else [],
                         "scope": "repository", "namespace": "repository",
                         "groups": context["groups"]},
        "resources": {"resources": len(inventory),
                      "manifest_bytes": sum(r["bytes"] for r in inventory),
                      "inventory_sha256": b.sha256(b.encoded(inventory))},
        "provenance": {"lock_sha256": lock},
        "licenses": context["licenses"], "files": files,
        "file_count": len(files) + 1, "expanded_bytes": 0,
    }
    for _ in range(10):
        size = sum(item["bytes"] for item in files) + len(b.encoded(bundle))
        if size == bundle["expanded_bytes"]:
            return bundle
        bundle["expanded_bytes"] = size
    raise ValueError("expanded-size accounting did not converge")


def validate_manifest(bundle, content, capabilities, resource_apis):
    b.keys(bundle, "package_format dataset source requirements resources provenance licenses files file_count expanded_bytes")
    b.keys(bundle["dataset"], "name version selection metadata")
    dataset = bundle["dataset"]
    b.require(all(isinstance(dataset[k], str) and re.fullmatch(NAME, dataset[k])
                  for k in ("name", "selection")) and dataset["metadata"] == "dataset.json"
              and isinstance(dataset["version"], str)
              and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.-]+)?", dataset["version"]),
              "invalid dataset identity")
    b.keys(bundle["source"], "repository commit")
    b.require(bundle["source"]["repository"] == b.REPOSITORY and
              re.fullmatch(r"[0-9a-f]{40}", bundle["source"]["commit"]), "invalid source")
    b.keys(bundle["provenance"], "lock_sha256")
    b.digest("sha256:" + bundle["provenance"]["lock_sha256"])
    req = bundle["requirements"]
    b.keys(req, "resource_apis capabilities scope namespace groups")
    b.require(isinstance(req["resource_apis"], list) and req["resource_apis"] in
              ([b.API], [b.RBAC_API], sorted([b.API, b.RBAC_API])), "unsupported resource API")
    b.require(req["capabilities"] == ([b.CAPABILITY] if b.API in req["resource_apis"] else [])
              and req["scope"] == "repository" and req["namespace"] == "repository",
              "unsupported capability or scope")
    b.require(isinstance(req["groups"], list) and all(valid_group_name(g) for g in req["groups"])
              and req["groups"] == sorted(set(req["groups"])),
              "invalid group prerequisites")
    if capabilities is None and resource_apis is not None and not req["capabilities"]:
        capabilities = []
    b.require((capabilities is None) == (resource_apis is None), "supply both target capabilities and resource APIs")
    if capabilities is not None:
        b.require(set(req["capabilities"]) <= set(capabilities), "target lacks required capabilities")
        b.require(set(req["resource_apis"]) <= set(resource_apis), "target lacks required resource APIs")
    b.keys(bundle["resources"], "resources manifest_bytes inventory_sha256")
    b.integer(bundle["resources"]["resources"], b.MAX_FILES)
    b.integer(bundle["resources"]["manifest_bytes"], b.MAX_EXPANDED)
    b.digest("sha256:" + bundle["resources"]["inventory_sha256"])
    b.require(bundle["licenses"] in (["LICENSE"], list(b.datasets.LICENSES)), "unsupported license notices")
    b.integer(bundle["file_count"], b.MAX_FILES)
    b.integer(bundle["expanded_bytes"], b.MAX_EXPANDED)
    files = bundle["files"]
    b.require(isinstance(files, list) and len(files) + 1 == bundle["file_count"], "file count mismatch")
    expected, total = {}, len(content)
    for item in files:
        b.keys(item, "path bytes sha256")
        path = item["path"]
        b.require(path != "bundle.json" and path not in expected, "duplicate inventory path")
        b.integer(item["bytes"], b.file_limit(path, True))
        b.digest("sha256:" + item["sha256"])
        total += item["bytes"]
        expected[path] = item
    b.require(list(expected) == sorted(expected) and total == bundle["expanded_bytes"]
              and {"dataset.json", *bundle["licenses"]} <= expected.keys(), "invalid payload inventory")
    return expected


def verify_resources(metadata, bundle, actual, read_document):
    b.keys(metadata, "format_version dataset_version selection inventory")
    b.require(type(metadata["format_version"]) is int and metadata["format_version"] == 2
              and metadata["dataset_version"] == bundle["dataset"]["version"]
              and metadata["selection"] == bundle["dataset"]["selection"], "dataset identity mismatch")
    records = metadata["inventory"]
    b.require(isinstance(records, list) and records and len(records) <= b.MAX_FILES, "invalid inventory")
    summary = {"resources": len(records), "manifest_bytes": sum(r["bytes"] for r in records),
               "inventory_sha256": b.sha256(b.encoded(records))}
    b.require(summary == bundle["resources"], "resource inventory mismatch")
    validator = Draft202012Validator(json.loads((b.ROOT / "schemas/category.schema.json").read_bytes()))
    seen, paths, identities, groups, apis = {}, set(), set(), set(), set()
    for record in records:
        b.keys(record, "path apiVersion kind name bytes sha256 depends_on")
        path, api, kind, name = (record[k] for k in ("path", "apiVersion", "kind", "name"))
        b.require((api, kind) in SUPPORTED, "unsupported resource API or kind")
        b.require(isinstance(name, str) and re.fullmatch(NAME, name) and
                  (api, kind, name) not in identities and path in actual and path not in paths
                  and path not in {"dataset.json", *bundle["licenses"]},
                  "invalid or duplicate resource identity")
        b.require({k: record[k] for k in ("bytes", "sha256")} ==
                  {k: actual[path][k] for k in ("bytes", "sha256")}, "resource file mismatch")
        b.require(path.endswith(".md" if kind == "CategoryTaxonomy" else ".yaml"),
                  "resource encoding mismatch")
        doc, body = read_document(path)
        b.keys(doc, "apiVersion kind metadata spec")
        b.require(doc["apiVersion"] == api and doc["kind"] == kind and
                  isinstance(doc["metadata"], dict) and doc["metadata"].get("name") == name
                  and "namespace" not in doc["metadata"], "resource identity or namespace mismatch")
        deps = []
        if kind == "CategoryTaxonomy":
            validator.validate(doc)
            b.require("media" not in doc["spec"], "external media is unsupported")
            ref = doc["spec"].get("parentRef")
            if ref is not None:
                b.require(set(ref) <= {"apiVersion", "kind", "name"} and
                          ref.get("apiVersion", api) == api and ref.get("kind", kind) == kind,
                          "unsupported parent reference")
                deps.append((api, kind, ref["name"]))
            for target in re.findall(r"\]\(([^)]+)\)", body):
                if "://" not in target:
                    b.require(b.posixpath.normpath(b.posixpath.join(b.posixpath.dirname(path), target)) in actual,
                              "broken local navigation")
        else:
            b.keys(doc["metadata"], "name")
            b.require(not body.strip(), "unexpected YAML body")
            spec = doc["spec"]
            if kind == "Role":
                b.keys(spec, "rules")
                b.require(isinstance(spec["rules"], list) and 0 < len(spec["rules"]) <= 100, "invalid RBAC rules")
                for rule in spec["rules"]:
                    b.keys(rule, "resources verbs")
                    for field, pattern, limit in (("resources", r"\*|[A-Za-z][A-Za-z0-9]*(?:/[a-z][a-z-]*)?", 128),
                                                  ("verbs", r"\*|[a-z][a-z-]*", 32)):
                        values = rule[field]
                        b.require(isinstance(values, list) and 0 < len(values) <= limit and
                                  all(isinstance(v, str) and len(v) <= 256 and re.fullmatch(pattern, v) for v in values),
                                  "invalid RBAC rule")
            else:
                b.keys(spec, "roleRef subjects")
                b.keys(spec["roleRef"], "kind name")
                b.require(spec["roleRef"]["kind"] == "Role", "unsupported role reference")
                deps.append((api, "Role", spec["roleRef"]["name"]))
                subjects = spec["subjects"]
                b.require(isinstance(subjects, list) and 0 < len(subjects) <= 1000, "invalid subjects")
                for subject in subjects:
                    b.keys(subject, "kind name")
                    b.require(subject["kind"] == "Group" and valid_group_name(subject["name"]),
                              "unsupported subject")
                    groups.add(subject["name"])
        b.require(all(dep in seen for dep in deps), "missing or unordered dependency")
        b.require(record["depends_on"] == [seen[dep] for dep in deps], "declared dependency mismatch")
        seen[(api, kind, name)] = path
        paths.add(path)
        identities.add((api, kind, name))
        apis.add(api)
    b.require(set(seen.values()) | {"dataset.json", *bundle["licenses"]} == set(actual),
              "unexpected payload content")
    b.require(sorted(apis) == bundle["requirements"]["resource_apis"]
              and sorted(groups) == bundle["requirements"]["groups"], "inconsistent requirements")
