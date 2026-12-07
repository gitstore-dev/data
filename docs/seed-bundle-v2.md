# Shared seed bundle v2

`gitstore.seed/v2` is a data-only envelope shared by category and RBAC
datasets. It does not reinterpret or replace either
[`gitstore.seed/v1`](seed-bundle-v1.md) or
[`gitstore.rbac-seed/v1`](rbac-seed.md). Existing v1 readers and artifacts
retain their original behavior. A v1-only reader must reject v2. The dataset
version is independent of the envelope version and release tag.

The published selections are `category:<release-version>-starter`,
`category:<release-version>-full` and `rbac:<release-version>-demo`.
The RBAC dataset name is `demo-rbac` but its v2 selection is `demo`. A
`category:latest` alias, if published, points to the newest published starter.
Resolve aliases to an operator-approved digest before use.

## Envelope and identity

The OCI layout, canonical JSON, USTAR/gzip profile, deterministic file
ordering, and bounds are as in the v1 category contract. The artifact type is
`application/vnd.gitstore.seed.v2`; the single layer is
`application/vnd.gitstore.seed.v2.tar+gzip`. The OCI index reference is
`<dataset-version>-<selection>`. `checksums.json` identifies the archive and
OCI manifest separately. An approved digest verifies integrity against that
trust anchor, not publisher identity. Source commit and lock hash are
provenance claims, not independently authenticated evidence.

`bundle.json` has exactly these fields:

* `package_format`: `gitstore.seed/v2`.
* `dataset`: `name`, `version`, `selection`, `metadata` (`dataset.json`).
* `source`: `repository` and full Git SHA-1 `commit`.
* `requirements`: sorted `resource_apis`, `capabilities`, `scope`
  (`repository`), `namespace` (`repository`), and sorted `groups`.
* `resources`: resource count `resources`, `manifest_bytes` and
  `inventory_sha256` of canonical JSON for the inventory.
* `provenance`: `lock_sha256`, the source dataset lock's hex SHA-256.
* `licenses`: `["LICENSE"]` or `["LICENSE", "LICENSE-SHOPIFY"]`.
* `files`: all payload files other than `bundle.json`, sorted by path, each
  with `path`, byte count `bytes`, and hex `sha256`.
* `file_count` and `expanded_bytes`: include `bundle.json`; size is computed
  to a fixed point without a self-checksum.

`dataset.json` has exactly `format_version: 2`, `dataset_version`, `selection`
and `inventory`. Dataset version and selection match the envelope. Inventory
is **write order**, not archive order. Each record has exactly `path`,
`apiVersion`, `kind`, `name`, `bytes`, hex `sha256`, and `depends_on` (a list
of resource paths). Each dependency must precede its dependent and correspond
exactly to the resource's supported references. Unique resource identities
are `(apiVersion, kind, name)`; paths are unique. Every resource file must
appear in both inventories and match its declared bytes and digest. No extra
files are allowed.

Group subject names are exact identifiers, not DNS resource names. This
package profile accepts nonblank, valid UTF-8 names up to 256 bytes without
control characters; it does not case-fold or Unicode-normalize them. The
`requirements.groups` list must be the sorted, unique set of exact subject
names. These are v2 package-validation limits, not a complete statement of a
target server's binding validator, trusted identity sources, or effective
principal rules. A syntactically valid name does not prove that the target
trusts, recognizes, or assigns that group.

In addition to the v1 category and demo-RBAC paths, resources may use
`resources/<optional-components>/<name>.md` or `.yaml`: lowercase ASCII
alphanumeric and hyphen components only, at most 100 path bytes. Resource files are bounded
to 1 MiB for Markdown or 64 KiB for YAML. No path traversal, executable,
script, archive link, directory entry, special file, or undeclared file is
permitted. Markdown and YAML are data, never instructions to execute. The
global file, archive, metadata and expanded-size limits from v1 still apply.

## Supported profiles

The exact allowed `(apiVersion, kind)` pairs are:

* `catalog.gitstore.dev/v1beta1`, `CategoryTaxonomy`: Markdown frontmatter
  conforms to the vendored category schema; namespace is omitted; no external
  media references. Parent references must refer to an earlier category in the
  same bundle, with omitted or matching API/kind and no namespace or
  system-managed selectors. Relative Markdown links must resolve inside the
  bundle. The target must provide `repository-scoped-namespace-inference`.
* `rbac.authorization.gitstore.dev/v1beta1`, `Role` and `RoleBinding`: YAML
  with name-only metadata and no namespace. Roles have bounded resource/verb
  rule lists. Bindings reference an earlier bundled Role and bounded Group
  subjects. Every distinct subject name must appear in `requirements.groups`.
  Subject names are compared exactly; namespace-looking strings do not declare
  standardized groups. For the pinned GitStore authorization-group contract,
  `system:group:<name>` denotes a trusted directory-group mapping on the
  documented Kratos path, not a catalog of pre-created groups. The name
  `demo-readers` is not standardized, and a bare `demo-readers` subject does
  not match `system:group:demo-readers`.

The envelope permits new dataset names, selections, resource names, rules,
and paths within these profiles without changing the consumer. It does not
permit unknown APIs, kinds, capabilities, namespaces, external dependencies,
reference types, or arbitrary new executable resource profiles. These require
an explicit compatible consumer/contract update. A future dataset author can
construct v2 metadata and context and call `bundles.write_package(...,
package_format=bundles.V2_FORMAT, v2_context=context)`; its output is verified
before publication. `tools/seed_v2.py` converts the current locked selections.

## Consumer preflight and failure semantics

Before any writes, obtain an independently approved archive or OCI digest;
verify the complete envelope, all payloads and profiles, dependencies, limits,
and target requirements. Obtain authoritative evidence for the actual
deployment's APIs, capabilities, repository and effective namespace, and check
permissions, conflicts and references. No discovery API is asserted by this
contract: unresolved support fails closed. Optional verifier target sets are
caller-provided assertions, not discovery and not a complete preflight.

RBAC packages are access grants, not ordinary catalog data. Explicitly review
every rule, scope, group, trusted identity-provider mapping and membership;
groups must already exist and bindings do not create identities. A matching
digest or generic profile validation does not establish that a grant is safe.
Do not silently apply RBAC as part of category installation.

Submit in inventory order only after preflight. If any submission fails, stop;
report completed, failed and unattempted resources. No atomicity, rollback,
admission, reference resolution or effective authorization is promised by a
bundle or a successful push. Consumers must check those through supported
target mechanisms and must not report full success based only on submission.
Verification and extraction do not write to a GitStore target.

## Building and verifying

Use a clean committed source tree and existing dependencies:

```sh
.venv/bin/python tools/bundles.py build --format v2 --dataset shopify-categories --selection starter --output dist/starter-v2
.venv/bin/python tools/bundles.py build --format v2 --dataset shopify-categories --selection full --output dist/full-v2
.venv/bin/python tools/bundles.py build --format v2 --dataset demo-rbac --output dist/demo-v2
.venv/bin/python tools/bundles.py verify --package dist/demo-v2 --oci-digest sha256:<approved-manifest-digest>
```

Default `build` remains v1. The builder validates committed source and lock
inputs before producing a v2 package; RBAC lock regeneration after an
intentional dataset version/content change is
`.venv/bin/python tools/rbac_demo.py lock`. The `verify` command detects all
three formats without converting them.
