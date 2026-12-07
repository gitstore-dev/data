# RBAC demo seed

This guide covers the RBAC demo payload and consumer handoff. The current
shared package format is `gitstore.seed/v2`, with dataset name `demo-rbac` and
selection `demo`. The separate `gitstore.rbac-seed/v1` format is also
documented below; its selection is `demo-rbac`. Neither format is described
here as deprecated. Both use
resource API `rbac.authorization.gitstore.dev/v1beta1`. The data repository
can build and verify these packages; the current CLI seed reader does not
support RBAC or shared v2.

## Purpose and scope

The seed is intended to supply reusable demo roles and bindings to group
subjects. Roles express permissions; bindings associate those roles with group
identifiers. Keep these authorization resources separate from the Shopify
`starter` and `full` category datasets: importing categories must not silently
grant access, and an operator should be able to review the RBAC seed independently.
Demo roles are examples, not a production authorization policy. Review each
role's actual rules and scope against least privilege before use; do not assume
that a role name fully describes its effective permissions.

The existing source under `datasets/rbac-demo/` remains dataset version `0.1.0`
and uses namespace-scoped resources, not cluster-wide roles or bindings:

| Resource | Name | Purpose |
| --- | --- | --- |
| `Role` | `demo-repository-reader` | Grants `read` on `repository/contents`. |
| `RoleBinding` | `demo-repository-reader-binding` | Binds that role to `Group/demo-readers`. |

The manifests omit namespace for portability. The target must support their
effective namespace and scope; confirm the bundle requirements and target
deployment before use.

Group subjects are exact identifiers, not identity records. **Bindings create
no users or groups** and do not assign group membership. The existing dataset
`0.1.0` subject is the bare `demo-readers`; the future shared-v2 dataset
`0.2.0` subject is
`system:group:demo-readers`. On the pinned GitStore/Kratos path, that prefixed
name is a trusted directory-group mapping, not a standardized group instance.
The directory must provide and map the exact group name. The prefix does not
prove that a group exists, that an actor belongs to it, or that a deployment
uses the documented provider path. No startable production profile composing
Scylla, OPA, `oidc-jwt`, and the Kratos user directory is established here; a
quickstart identity overlay alone is not evidence that Kratos or OPA is selected.
Group names are exact and case-sensitive; do not rewrite subjects or infer
effective membership from profile data.

The published root release `v0.2.0` remains unchanged: its demo bundle uses
the shared `gitstore.seed/v2` format with dataset version `0.1.0`, its
requirements list contains bare `demo-readers`, its archive digest
is `sha256:dd4e3da88d95b32a22b079cea6e57a7743a7bd789c51879c3e2ea41e1060a94a`,
and its OCI manifest digest is
`sha256:2824dfd4bef2432aa0e0a83e74c733811af1f9a56206dabd1dfd3eb684b6f6ce`.
Do not rebuild or replace those assets. The future v2 source and its lock are
separate from the existing `0.1.0` source and lock.

If the target cannot establish trusted membership, do not apply the binding as
an access grant. Keep cluster-wide and namespace-scoped grants distinct and
review the scope of each binding. A separate
[production baseline proposal](https://github.com/gitstore-dev/GitStore/blob/feat/standard-groups-public-rbac/docs/implementation/proposed-rbac-production-baseline.md)
is under review in [GitStore PR #657](https://github.com/gitstore-dev/GitStore/pull/657);
it is not included in either demo package.

## Shared v2 package

Use the common v2 envelope for new RBAC bundles. Its complete normative
contract, including all `bundle.json` and `dataset.json` fields, resource
inventory, ordering, allowlisted resource profiles, requirements, package
bounds and preflight, is in [Shared seed bundle v2](seed-bundle-v2.md).
The v2 dataset name is `demo-rbac`, while the v2 selection is `demo`; do not
confuse these with the `gitstore.rbac-seed/v1` selection described below.

The future demo source is dataset version `0.2.0` in
`datasets/rbac-demo-v2.json`, with its resource files under `resources/access/`
and digest lock in `datasets/rbac-demo-v2.lock.json`. The existing source,
`datasets/rbac-demo.json`, remains at version `0.1.0` for the separate RBAC
v1 format and the published release's tagged source.
The v2 package's `requirements.groups` is derived from its exact
`system:group:demo-readers` subject. This is only an identifier for the
documented trusted directory-group path; it does not create or enroll a group.

Build and verify locally from committed inputs:

```sh
.venv/bin/python tools/rbac_demo_v2.py validate
.venv/bin/python tools/bundles.py build --format v2 --dataset demo-rbac --output dist/demo-rbac-v2
.venv/bin/python tools/bundles.py verify --package dist/demo-rbac-v2 --oci-digest sha256:<approved-manifest-digest>
```

After an intentional v2 source or dataset-version change, regenerate both
metadata inventory and lock with
`.venv/bin/python tools/rbac_demo_v2.py lock`. The existing v1 dataset keeps its
separate `.venv/bin/python tools/rbac_demo.py lock` command and unchanged v1
verification rules.

Verification is offline content/integrity validation, not a connection to a
target and not an import. Require an independently approved archive or OCI
manifest digest; the lock hash embedded in the bundle is provenance, not a
trust anchor.

## `gitstore.rbac-seed/v1` bundle contract

The package is data-only: no scripts, executables, credentials, user or group
records are included. Its OCI image manifest uses schema version 2, media type
`application/vnd.oci.image.manifest.v1+json`, artifact type
`application/vnd.gitstore.rbac-seed.v1`, a two-byte `{}` empty config of type
`application/vnd.oci.empty.v1+json`, and one
`application/vnd.gitstore.rbac-seed.v1.tar+gzip` layer titled `seed.tar.gz`.
The layer bytes are also the standalone offline archive. The layout contains
`oci-layout`, `index.json`, content-addressed blobs, `manifest.json`,
`seed.tar.gz` and `checksums.json`. The index reference is
`<dataset-version>-demo-rbac`. The OCI manifest annotates the source
repository and commit, dataset version, MIT license and selection.

The archive contains `bundle.json` first, then the remaining regular files
in ASCII path order: `dataset.json`, `LICENSE`, and these resource YAML files:

- `datasets/rbac-demo/demo-repository-reader.yaml`: `Role/demo-repository-reader`.
- `datasets/rbac-demo/demo-repository-reader-binding.yaml`:
  `RoleBinding/demo-repository-reader-binding`.

These identity-to-path mappings are required. The source dataset definition
and lock are not payload files. There are no directory entries or undeclared
files. Archive order is **not** dependency order: a consumer must process the
role before its binding.

`bundle.json` has exactly these fields:

| Field | Required value or meaning |
| --- | --- |
| `package_format` | `gitstore.rbac-seed/v1` |
| `dataset` | Exactly `name`, `version`, `selection`, `metadata`; name and selection are `demo-rbac`, metadata is `dataset.json`, and version is the dataset version. |
| `source` | Exactly `repository` (`https://github.com/gitstore-dev/data`) and full 40-character lowercase Git SHA-1 `commit`. |
| `requirements` | Exactly `resource_apis: ["rbac.authorization.gitstore.dev/v1beta1"]` and `capabilities: []`. |
| `resources` | Exactly `resources`, `manifest_bytes`, `inventory_sha256`, matching `dataset.json`. |
| `provenance` | Exactly `dataset_lock_sha256`, the lowercase hexadecimal SHA-256 of the authoring lock. |
| `licenses` | Exactly `["LICENSE"]`. |
| `files` | Every other payload file in ASCII path order; each entry has exactly `path`, `bytes` and lowercase hexadecimal `sha256`. |
| `file_count` | Total regular files, including `bundle.json`. |
| `expanded_bytes` | Sum of all regular-file lengths, including `bundle.json`, excluding tar headers and padding. |

`dataset.json` has exactly `format_version` (integer `1`), `dataset_version`,
`selection`, `resources` (count), `manifest_bytes` (sum of resource bytes),
`inventory_sha256` and `inventory`. Dataset version and selection match
`bundle.json`. Inventory entries are sorted by path and have exactly `path`,
`kind`, `name`, `bytes` and lowercase hexadecimal `sha256`; resource names
and paths are unique and must match the YAML and the bundle file inventory.
`inventory_sha256` hashes the inventory JSON encoded as UTF-8 with sorted
keys, two-space indentation, unescaped Unicode and a final newline.

Resource YAML uses the RBAC API above and only `Role` and `RoleBinding`, with
exactly `apiVersion`, `kind`, `metadata` and `spec`; metadata contains only
`name`. Role specs contain rules with `resources` and `verbs`; binding specs
contain a `roleRef` to a Role in the same bundle and `subjects` of kind `Group`.
Neither namespace nor system-managed fields are included. Version 1 accepts
exactly the two identities and exact rule, role reference and group subject
listed above; other rules, groups or resource identities must be rejected.
Consumers must validate resource contents and references rather than trust the
inventory alone.

The canonical JSON, USTAR/gzip profile, safe extraction rules and common
upper bounds in the [category contract](seed-bundle-v1.md#reproducibility-profile-and-limits)
also apply to this format, except that each RBAC YAML resource is limited to
64 KiB. A consumer must enforce finite limits, reject duplicate keys and
paths, verify declared file sizes and digests, reject undeclared content, and
check the entire package before extraction or writes. An independently approved
archive digest identifies `seed.tar.gz`; an approved OCI manifest digest
identifies the manifest and its descriptor chain. These are different objects.
Digest matching proves integrity against the chosen trust anchor, not publisher
authentication. The embedded lock checksum is provenance, not an independent
trust anchor.

## Requirements and preflight

Before any resource write, an eventual consumer must:

1. Obtain an archive or OCI manifest digest from an operator-approved trust
   source, verify the corresponding bytes against it, and validate the format,
   inventory and resource contents.
2. Obtain authoritative evidence that the actual deployment supports every
   required RBAC resource API, target capability, scope and reference used by
   the bundle. Reject unsupported **or unresolved** requirements before writes.
   The bundle declares the RBAC resource API above and no additional
   capability identifiers. Its discovery/compatibility contract is not
   established here; category namespace-inference requirements must not be
   assumed to apply to this separate RBAC bundle.
3. Check the target namespace and repository, permissions to submit the
   resources, existing-resource conflicts and role references. Review group
   subjects against the trusted identity provider and confirm the intended
   grants and scopes.
4. Account for dependency ordering and materialization: bindings should refer
   only to roles available at the appropriate scope. Submission, admission,
   resolved references and effective authorization are distinct outcomes;
   verify them through supported target mechanisms rather than assuming a
   successful Git push means access is active.

The bundle verifier's optional target-support checks operate only on explicitly
supplied sets and do not discover a server's capabilities. Supplying sets does
not verify trusted group membership or complete an RBAC preflight. A verified
artifact, parser revision or schema alone does not establish target
compatibility or runtime readiness.

## Package and CLI handoff

The existing [`gitstore.seed/v1` category contract](seed-bundle-v1.md) allows
only the specified Shopify category payload and is not an RBAC package
specification. Do not infer its compatibility from the category package or
place RBAC files into a category archive under the existing contract.

The CLI implements `gs seed` for category v1 bundles
([CLI PR #87](https://github.com/gitstore-dev/cli/pull/87)). Its current v1
category reader rejects the separate RBAC v1 package format and OCI artifact
type; it also does not understand the shared `gitstore.seed/v2` envelope.
Therefore `gs seed` cannot import either RBAC format. No RBAC import command,
flags, defaults or release availability are specified by this guide.
