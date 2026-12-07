#!/usr/bin/env python3
"""Validate, inventory, and lock the reusable demo RBAC dataset."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping

import yaml


ROOT = Path(__file__).resolve().parents[1]
METADATA_PATH = Path("datasets/rbac-demo.json")
DATASET_DIR = Path("datasets/rbac-demo")
LOCK_PATH = Path("datasets/rbac-demo.lock.json")
API_VERSION = "rbac.authorization.gitstore.dev/v1beta1"
SEED_FORMAT = "gitstore.rbac-seed/v1"
DATASET_ID = "demo-rbac"
_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_RESOURCE = re.compile(r"^(?:\*|[A-Za-z][A-Za-z0-9]*(?:/[a-z][a-z-]*)?)$")
_VERB = re.compile(r"^(?:\*|[a-z][a-z-]*)$")


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def _fail(message: str) -> None:
    raise ValueError(message)


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        return _read_yaml_from_text(path.read_text(encoding="utf-8"), path.as_posix())
    except (OSError, yaml.YAMLError) as exc:
        _fail(f"{path}: cannot parse YAML: {exc}")


def _read_yaml_from_text(text: str, source: str = "YAML") -> dict[str, Any]:
    try:
        value = yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        _fail(f"{source}: cannot parse YAML: {exc}")
    if not isinstance(value, dict):
        _fail(f"{source}: resource must be a YAML object")
    return value


def _check_exact_keys(value: Mapping[str, Any], allowed: set[str], context: str) -> None:
    extra = set(value) - allowed
    if extra:
        _fail(f"{context}: unsupported fields: {', '.join(sorted(extra))}")


def _check_name(name: Any, context: str) -> None:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        _fail(f"{context}: expected a lowercase DNS-style name")


def _validate_role(document: Mapping[str, Any]) -> None:
    context = "Role"
    _check_exact_keys(document, {"apiVersion", "kind", "metadata", "spec"}, context)
    if document.get("apiVersion") != API_VERSION or document.get("kind") != "Role":
        _fail(f"{context}: unexpected apiVersion or kind")
    metadata = document.get("metadata")
    if not isinstance(metadata, dict):
        _fail(f"{context}: metadata must be an object")
    _check_exact_keys(metadata, {"name"}, f"{context}.metadata")
    _check_name(metadata.get("name"), f"{context}.metadata.name")
    spec = document.get("spec")
    if not isinstance(spec, dict):
        _fail(f"{context}: spec must be an object")
    _check_exact_keys(spec, {"rules"}, f"{context}.spec")
    rules = spec.get("rules")
    if not isinstance(rules, list) or not rules:
        _fail(f"{context}.spec.rules must be a non-empty array")
    for rule in rules:
        if not isinstance(rule, dict):
            _fail(f"{context}.spec.rules entries must be objects")
        _check_exact_keys(rule, {"resources", "verbs", "resourceNames", "when"}, f"{context}.rule")
        for field, pattern in (("resources", _RESOURCE), ("verbs", _VERB)):
            values = rule.get(field)
            if not isinstance(values, list) or not values:
                _fail(f"{context}.rule.{field} must be a non-empty array")
            if any(not isinstance(value, str) or not pattern.fullmatch(value) for value in values):
                _fail(f"{context}.rule.{field} contains an invalid value")

    # Keep the reusable demo intentionally read-only and narrow.
    expected = [{"resources": ["repository/contents"], "verbs": ["read"]}]
    if rules != expected:
        _fail("demo Role must grant only read on repository/contents")


def _validate_binding(document: Mapping[str, Any]) -> None:
    context = "RoleBinding"
    _check_exact_keys(document, {"apiVersion", "kind", "metadata", "spec"}, context)
    if document.get("apiVersion") != API_VERSION or document.get("kind") != "RoleBinding":
        _fail(f"{context}: unexpected apiVersion or kind")
    metadata = document.get("metadata")
    if not isinstance(metadata, dict):
        _fail(f"{context}: metadata must be an object")
    _check_exact_keys(metadata, {"name"}, f"{context}.metadata")
    _check_name(metadata.get("name"), f"{context}.metadata.name")
    spec = document.get("spec")
    if not isinstance(spec, dict):
        _fail(f"{context}: spec must be an object")
    _check_exact_keys(spec, {"roleRef", "subjects"}, f"{context}.spec")
    role_ref = spec.get("roleRef")
    if not isinstance(role_ref, dict):
        _fail(f"{context}.spec.roleRef must be an object")
    _check_exact_keys(role_ref, {"kind", "name"}, f"{context}.spec.roleRef")
    if role_ref != {"kind": "Role", "name": "demo-repository-reader"}:
        _fail("demo RoleBinding must refer to the repository-scoped demo Role")
    subjects = spec.get("subjects")
    if subjects != [{"kind": "Group", "name": "demo-readers"}]:
        _fail("demo RoleBinding must bind only the existing Group/demo-readers subject")


def _validate_dataset(metadata: Mapping[str, Any], documents: Mapping[str, Mapping[str, Any]]) -> None:
    _check_exact_keys(
        metadata,
        {"apiVersion", "id", "version", "scope", "resources", "subjects", "identityPrerequisite"},
        "dataset metadata",
    )
    if metadata.get("apiVersion") != SEED_FORMAT or metadata.get("id") != DATASET_ID:
        _fail("dataset metadata has an unexpected format or id")
    if not isinstance(metadata.get("version"), str) or not metadata["version"]:
        _fail("dataset metadata.version must be a non-empty string")
    if metadata.get("scope") != "repository":
        _fail("demo dataset must remain repository-scoped")
    resources = metadata.get("resources")
    if not isinstance(resources, list) or len(resources) != 2:
        _fail("demo metadata must list exactly two resources")
    paths: list[str] = []
    identities: set[tuple[str, str]] = set()
    for resource in resources:
        if not isinstance(resource, dict) or set(resource) != {"kind", "name", "path"}:
            _fail("each metadata resource must contain kind, name, and path")
        _check_name(resource.get("name"), "dataset resource name")
        path = resource.get("path")
        if not isinstance(path, str) or not path.startswith(f"{DATASET_DIR.as_posix()}/"):
            _fail("dataset resource paths must stay under datasets/rbac-demo/")
        if path in paths:
            _fail(f"duplicate dataset resource path: {path}")
        paths.append(path)
        identity = (resource["kind"], resource["name"])
        if identity in identities:
            _fail(f"duplicate dataset resource identity: {identity}")
        identities.add(identity)
        document = documents.get(path)
        if document is None:
            _fail(f"dataset resource is missing: {path}")
        if document.get("kind") != resource["kind"] or document.get("metadata", {}).get("name") != resource["name"]:
            _fail(f"dataset resource metadata does not match {path}")
        if resource["kind"] == "Role":
            _validate_role(document)
        elif resource["kind"] == "RoleBinding":
            _validate_binding(document)
        else:
            _fail(f"unsupported demo resource kind: {resource['kind']}")

    actual_paths = sorted(
        path.relative_to(ROOT).as_posix() for path in (ROOT / DATASET_DIR).glob("*.yaml")
    )
    if sorted(paths) != actual_paths:
        _fail("metadata resource list must exactly match YAML files in datasets/rbac-demo/")
    expected_subjects = [{"kind": "Group", "name": "demo-readers", "mustExist": True}]
    if metadata.get("subjects") != expected_subjects:
        _fail("demo metadata must declare the existing Group/demo-readers subject")
    note = metadata.get("identityPrerequisite")
    if not isinstance(note, str) or "does not create identities" not in note:
        _fail("metadata must state that bindings do not create identities")


def snapshot() -> dict[str, Any]:
    """Return a validated, deterministic inventory of source metadata and manifests."""
    metadata_file = ROOT / METADATA_PATH
    try:
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _fail(f"{METADATA_PATH}: cannot parse JSON: {exc}")
    if not isinstance(metadata, dict):
        _fail(f"{METADATA_PATH}: metadata must be an object")

    resources = metadata.get("resources")
    if not isinstance(resources, list):
        _fail("dataset metadata.resources must be an array")
    documents: dict[str, dict[str, Any]] = {}
    source_paths = [METADATA_PATH.as_posix()]
    for resource in resources:
        if not isinstance(resource, dict) or not isinstance(resource.get("path"), str):
            _fail("dataset resource entries must include a path")
        relative = Path(resource["path"])
        if relative.is_absolute() or ".." in relative.parts:
            _fail(f"invalid dataset path: {relative}")
        source_paths.append(relative.as_posix())
        documents[relative.as_posix()] = _read_yaml(ROOT / relative)
    _validate_dataset(metadata, documents)

    inventory = []
    for relative in sorted(source_paths):
        path = ROOT / relative
        data = path.read_bytes()
        inventory.append(
            {
                "path": relative,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
    return {
        "apiVersion": metadata["apiVersion"],
        "id": metadata["id"],
        "dataset_version": metadata["version"],
        "resources": metadata["resources"],
        "inventory": inventory,
    }


def verify_lock(current: Mapping[str, Any]) -> None:
    """Raise ValueError unless current snapshot equals the committed lock."""
    try:
        lock = json.loads((ROOT / LOCK_PATH).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _fail(f"{LOCK_PATH}: cannot read lock: {exc}")
    if not isinstance(lock, dict) or lock.get("snapshot") != current:
        _fail(f"{LOCK_PATH} is stale; run `.venv/bin/python tools/rbac_demo.py lock`")


def write_lock(current: Mapping[str, Any]) -> None:
    lock = {"lock_version": 1, "snapshot": current}
    path = ROOT / LOCK_PATH
    path.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("validate", "lock"))
    args = parser.parse_args(argv)
    try:
        current = snapshot()
        if args.command == "lock":
            write_lock(current)
            print(f"Wrote {LOCK_PATH}")
        else:
            verify_lock(current)
            print(f"RBAC demo dataset valid: {len(current['resources'])} resources")
    except ValueError as exc:
        print(f"RBAC demo validation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
