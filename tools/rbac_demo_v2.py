#!/usr/bin/env python3
"""Validate, inventory, and lock the versioned shared-v2 RBAC demo source."""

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
METADATA_PATH = Path("datasets/rbac-demo-v2.json")
LOCK_PATH = Path("datasets/rbac-demo-v2.lock.json")
API_VERSION = "rbac.authorization.gitstore.dev/v1beta1"
EXPECTED_SUBJECT = "system:group:demo-readers"
ROLE_PATH = "resources/access/demo-repository-reader.yaml"
BINDING_PATH = "resources/access/demo-repository-reader-binding.yaml"
ROLE_NAME = "demo-repository-reader"
BINDING_NAME = "demo-repository-reader-binding"
ROLE_RULES = [{"resources": ["repository/contents"], "verbs": ["read"]}]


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
        value = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except (OSError, yaml.YAMLError) as exc:
        _fail(f"{path}: cannot parse YAML: {exc}")
    if not isinstance(value, dict):
        _fail(f"{path}: resource must be a YAML object")
    return value


def _read_metadata() -> dict[str, Any]:
    try:
        value = json.loads((ROOT / METADATA_PATH).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _fail(f"{METADATA_PATH}: cannot parse JSON: {exc}")
    if not isinstance(value, dict):
        _fail(f"{METADATA_PATH}: metadata must be an object")
    return value


def _validate_header(value: Mapping[str, Any]) -> None:
    if set(value) != {"format_version", "dataset_version", "selection", "inventory"}:
        _fail("v2 demo metadata has unsupported fields")
    if type(value["format_version"]) is not int or value["format_version"] != 2:
        _fail("v2 demo metadata format_version must be 2")
    if not isinstance(value["dataset_version"], str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)",
        value["dataset_version"],
    ):
        _fail("v2 demo dataset_version must be a stable semantic version")
    if value["selection"] != "demo":
        _fail("v2 demo selection must be demo")


def _expected_records() -> list[dict[str, Any]]:
    role = _read_yaml(ROOT / ROLE_PATH)
    binding = _read_yaml(ROOT / BINDING_PATH)
    if role != {
        "apiVersion": API_VERSION,
        "kind": "Role",
        "metadata": {"name": ROLE_NAME},
        "spec": {"rules": ROLE_RULES},
    }:
        _fail("v2 demo Role must grant only read on repository/contents")
    if binding != {
        "apiVersion": API_VERSION,
        "kind": "RoleBinding",
        "metadata": {"name": BINDING_NAME},
        "spec": {
            "roleRef": {"kind": "Role", "name": ROLE_NAME},
            "subjects": [{"kind": "Group", "name": EXPECTED_SUBJECT}],
        },
    }:
        _fail("v2 demo RoleBinding must bind only the trusted directory group")

    role_bytes = (ROOT / ROLE_PATH).read_bytes()
    binding_bytes = (ROOT / BINDING_PATH).read_bytes()
    return [
        {
            "path": ROLE_PATH,
            "apiVersion": API_VERSION,
            "kind": "Role",
            "name": ROLE_NAME,
            "bytes": len(role_bytes),
            "sha256": hashlib.sha256(role_bytes).hexdigest(),
            "depends_on": [],
        },
        {
            "path": BINDING_PATH,
            "apiVersion": API_VERSION,
            "kind": "RoleBinding",
            "name": BINDING_NAME,
            "bytes": len(binding_bytes),
            "sha256": hashlib.sha256(binding_bytes).hexdigest(),
            "depends_on": [ROLE_PATH],
        },
    ]


def metadata() -> dict[str, Any]:
    """Return the versioned v2 dataset metadata after validating its source files."""
    value = _read_metadata()
    _validate_header(value)
    expected = _expected_records()
    if value["inventory"] != expected:
        _fail(f"{METADATA_PATH} is stale; run `.venv/bin/python tools/rbac_demo_v2.py lock`")
    return value


def snapshot() -> dict[str, Any]:
    """Return a deterministic lock snapshot for the v2 demo metadata and resources."""
    value = metadata()
    source_paths = [METADATA_PATH.as_posix(), ROLE_PATH, BINDING_PATH]
    inventory = []
    for relative in sorted(source_paths):
        data = (ROOT / relative).read_bytes()
        inventory.append(
            {
                "path": relative,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
    return {
        "dataset_version": value["dataset_version"],
        "selection": value["selection"],
        "resources": value["inventory"],
        "inventory": inventory,
    }


def refresh() -> dict[str, Any]:
    """Refresh metadata digests from reviewed source files while keeping its version."""
    value = _read_metadata()
    _validate_header(value)
    value["inventory"] = _expected_records()
    (ROOT / METADATA_PATH).write_text(
        json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return snapshot()


def verify_lock(current: Mapping[str, Any]) -> None:
    """Raise ValueError unless current snapshot equals the committed lock."""
    try:
        lock = json.loads((ROOT / LOCK_PATH).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _fail(f"{LOCK_PATH}: cannot read lock: {exc}")
    if not isinstance(lock, dict) or lock.get("snapshot") != current:
        _fail(f"{LOCK_PATH} is stale; run `.venv/bin/python tools/rbac_demo_v2.py lock`")


def write_lock(current: Mapping[str, Any]) -> None:
    lock = {"lock_version": 1, "snapshot": current}
    (ROOT / LOCK_PATH).write_text(
        json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("validate", "lock"))
    args = parser.parse_args(argv)
    try:
        current = refresh() if args.command == "lock" else snapshot()
        if args.command == "lock":
            write_lock(current)
            print(f"Wrote {METADATA_PATH} and {LOCK_PATH}")
        else:
            verify_lock(current)
            print(f"RBAC v2 demo dataset valid: {len(current['resources'])} resources")
    except ValueError as exc:
        print(f"RBAC v2 demo validation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
