# Publishing and consuming data releases

The producer is [`release.yml`](../.github/workflows/release.yml) in
`gitstore-dev/data`. It builds category starter/full and RBAC demo bundles
**at release time**, publishing to **`ghcr.io/gitstore-dev/category`**,
**`ghcr.io/gitstore-dev/rbac`**, and this repository's GitHub Releases.
Generated archives, OCI blobs and signatures remain outside Git and Git LFS.
Core API, controller-manager and Git-service builds/startup have no dependency
on this workflow, registry or data release. This does not seed a running store.

## Producer trust and setup

- Release Please runs on pushes to `main`, opens/updates a Conventional Commit
  version PR, and creates a draft GitHub Release with its version tag when that
  PR merges. The same workflow automatically dispatches `release.yml` on `main`
  for the new tag. Manual dispatch remains available for recovery. There are no
  tag-push or release-event publication triggers to duplicate the automatic run.
  PR verification remains read-only and Python-only; its small synthetic fixture
  tests require no registry, signing identity, Go build or service.
- Install the release GitHub App on `gitstore-dev/data` with Contents, Issues,
  and Pull requests read/write permissions, as in GitStore and the CLI. Set
  repository variable `RELEASE_PLEASE_APP_CLIENT_ID` and secret
  `RELEASE_PLEASE_APP_PRIVATE_KEY`. Without the variable, proposal automation is
  skipped. The repository-scoped ephemeral App token lets generated PRs run CI;
  no PAT is used. The proposal job's separate `GITHUB_TOKEN` has `actions: write`
  solely to dispatch the publisher. Neither token becomes a GitStore credential.
- The input is an **existing** `v<dataset-version>` tag, for example `v0.1.0`.
  It must resolve to a commit reachable from reviewed `origin/main`, and match
  dataset definitions, the selection lock, `version.txt`, and the Release Please
  manifest. Annotated tags are supported.
  The tag is checked against GitHub again before and after publication.
- Configure a `data-release` environment restricted to `main`. Configure trusted
  maintainer approval according to the organization's release policy. Protect
  `main`, the release workflow and version tags with review/rulesets; do not move
  published version tags. The environment settings/rulesets are repository
  administration prerequisites, not changes made by this PR.
- The producer job alone requests `contents: write`, `packages: write`,
  `attestations: write`, and `id-token: write`. Checkout does not persist Git
  credentials. Registry and GitHub API credentials are step-scoped ephemeral
  `GITHUB_TOKEN` values, not credentials for a GitStore installation. No PAT or
  long-lived signing key is needed for the producer. Tagged source tests/builders
  receive an environment with publication/OIDC credentials removed; this is
  hygiene within a trusted job, not isolation for unreviewed build code.
- Use GitHub-hosted runners. Verification pins the certificate's repository,
  workflow `gitstore-dev/data/.github/workflows/release.yml`, source ref `main`,
  SLSA provenance predicate, and hosted-runner requirement. Forks, PR events,
  other refs and other signer workflows are rejected.
- The package source annotation associates the OCI artifacts with this repository.
  Grant this repository Actions access to existing GHCR `category` and `rbac` packages if
  needed. Newly created GHCR packages may be private even for public source:
  an organization maintainer must explicitly choose public visibility in the
  package settings for anonymous demo-data pulls. Keeping it private is supported.
  See GitHub's [container-registry authentication and visibility rules](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry).

Actions are pinned by commit; Python `3.12.12`, Go `1.26.11`, and ORAS Go SDK
`v3.0.0` are selected explicitly. The SDK dependency graph is checksummed in
`tools/registry/go.sum`. Ubuntu `24.04` hosted runner images can receive updates;
this is not a promise of a frozen OS image. The inventory records actual
Python/zlib versions, and committed codec vectors detect fixture drift. If an
unsigned partial draft cannot be reproduced under its original builder profile,
publication stops on the byte conflict: restore the reviewed original profile or
use a new version. Never refresh old assets to make a retry succeed. A complete
signed release is reused verbatim and does not depend on a later builder profile.

## Create a release

1. Merge reviewed changes using Conventional Commits. Release Please maintains
   the version PR, changelog, `version.txt`, `.release-please-manifest.json`, and
   the category dataset version in both definitions and selection lock. The
   RBAC dataset versions are independent of the release version. The existing
   `datasets/rbac-demo.json` and `datasets/rbac-demo.lock.json` remain a
   separate v1 compatibility source. Future shared-v2 demo changes use
   `datasets/rbac-demo-v2.json` and `datasets/rbac-demo-v2.lock.json`; after an
   intentional change, bump its dataset version and regenerate both metadata
   inventory and lock with `.venv/bin/python tools/rbac_demo_v2.py lock` in the
   same reviewed change. Do not rewrite the published root `v0.2.0` assets; a
   later root release carries future RBAC source. Release automation validates
   the source lock belonging to the tagged format and supports older tags that
   still have only the existing `rbac-demo.lock.json`. Do not change the
   separate Shopify taxonomy version.
2. Review and merge the Release Please PR. It creates the matching tag and draft
   release, then automatically dispatches publication from `main`. Any configured
   `data-release` environment approval still applies.
3. Check the publication run and the completed GitHub Release. To resume a failed
   dispatch or publication, dispatch the **same existing tag** from `main`:

   ```sh
   gh workflow run release.yml --repo gitstore-dev/data --ref main -f tag=v0.1.0
   ```

The initial `0.0.0` manifest and `version.txt` are an **unreleased baseline**, not
an existing release. `initial-version: 0.1.0` proposes the already authored dataset
version; the bootstrap SHA bounds initial history. Subsequent feature commits
advance `0.x` minor versions normally. Validation allows that explicit bootstrap
state, but tagged publication requires all version fields to match exactly.
Release Please creates the tag even for a draft (`force-tag-creation: true`);
the publisher finishes that draft only after signed assets and registry readback
succeed. Recovery can reuse the same draft and tag without replacing assets.

To preview the pinned Release Please engine locally without GitHub calls or
publication (optional; not a dependency of normal verification):

```sh
npm install --prefix /tmp/data-release-please --ignore-scripts --no-audit --no-fund release-please@17.6.0
GITSTORE_RELEASE_PLEASE_MODULE=/tmp/data-release-please/node_modules/release-please node tests/release_please_fixture.cjs
```

The preview checks the initial `0.1.0` and subsequent `0.2.0` feature proposals,
both category JSON version updates, unchanged selection content, and draft/tag settings.

The controller stays at the dispatch's main revision. It checks out a clean
temporary worktree at the tagged data revision, runs its unit tests, validates
the canonical catalogue/locks and builds all three bundles there. Release metadata
identifies the tagged **data source** commit; the signed attestation certificate
and statement identify the **producer workflow** execution/revision on `main`.
These revisions may differ when releasing a reviewed older tag.

Each selection gets a release-version tag: `category:0.1.0-starter`,
`category:0.1.0-full`, and `rbac:0.1.0-demo`. The RBAC dataset version inside
its bundle may differ from the release/tag version. `release.json` lists each
dataset identity and exact `ghcr.io/...@sha256:...` reference, OCI/archive
descriptors, source revision, Shopify release, dataset/package versions,
requirements, counts and expanded sizes. `category:latest` points to the
newest successfully promoted stable release's starter; prereleases never move it.

For version `0.1.0`, the nine GitHub Release assets are:

```text
gitstore-categories-0.1.0-starter.tar.gz
gitstore-categories-0.1.0-starter.oci.json
gitstore-categories-0.1.0-full.tar.gz
gitstore-categories-0.1.0-full.oci.json
gitstore-rbac-0.1.0-demo.tar.gz
gitstore-rbac-0.1.0-demo.oci.json
release.json
SHA256SUMS
provenance.jsonl
```

The archives are exactly the OCI layer bytes, not a repackaging. The `.oci.json`
files are exactly the final OCI manifests. `SHA256SUMS` covers all three archives,
all three OCI manifests and `release.json`. GitHub's attestation action signs all eight
base assets, **including `SHA256SUMS`**, and the producer verifies all eight against
the proof before uploading. The proof is not included in its own checksums or
subjects. OCI manifest digests are therefore bound directly by their signed
manifest-file subjects, as well as by the signed release inventory.

## Retry, conflicts and retention

There is one non-cancelling concurrency group for **all** publication versions.
GitHub Actions may replace an older pending run when another is queued; inspect
the queue and re-dispatch displaced releases. Re-dispatch the same
tag to recover an interrupted attempt; each attempt uses a fresh local workdir.

- New/unsigned partial versions are built at release time. Existing draft assets
  are compared byte-for-byte before uploads. Matching assets are retained;
  missing ones are added. An accepted upload with a lost response is discovered
  on retry. A 422 race response is resolved by comparing the existing bytes.
- Only a **zero-byte `starter` upload in a still-draft release** may be deleted
  and retried. This repairs GitHub's unfinished-upload placeholder; it does not
  replace an uploaded artifact. The repair is logged. No whole release or Git
  tag is deleted by the producer.
- Complete assets with valid existing provenance are downloaded, fully verified
  and reused without rebuilding or generating a new, different signature. A
  published release missing required assets/checksums/provenance fails closed;
  it is not silently repaired or rewritten.
- OCI blobs/manifests are copied by digest using ORAS SDK. Only a genuinely absent
  version tag may be created; a matching tag is reused, and a conflicting digest
  aborts. Authentication/transport/server errors are not treated as absence.
  Graph upload retries reuse existing content-addressed blobs. Final remote
  manifests and blobs are pulled back and compared with the source layout.
- The release remains a draft until all nine assets, their readback, the proof,
  all three registry references and the source Git tag pass verification. Failure can
  leave signed OCI version tags or an incomplete draft; the same-version retry
  finishes the transaction. There is no cross-service atomic transaction.
- After publication the producer checks all version tags again, enumerates
  public stable releases, and moves `category:latest` only for the newest.
  An older retry checks that `latest` already equals the newest starter instead
  of moving it. An unknown existing alias digest stops publication; investigate
  out-of-band writes rather than overwriting them. Prereleases never promote.
  Promotion checks the previous digest, writes the alias, reads it back and
  checks the release ordering again. An alias failure fails the workflow even
  though the immutable release may already be public: retry the newest release
  to finish promotion. `latest` can temporarily lag during such a failure.
- `release-format.json` selects v2 at the tagged source revision. Tags predating
  that file retain the original v1 asset set and `ghcr.io/gitstore-dev/data`
  references, including partial draft preparation and publication retries; they
  are never rebuilt as v2 or rewritten merely to move `latest`.

**GHCR version tags are mutable at the service level.** OCI has no portable
create-only tag CAS. The producer serializes/rechecks its own writes, but cannot
exclude another credential writing between a probe and tag creation. Restrict
both package namespaces to this exclusive producer, audit repository/package write
access, and prohibit out-of-band tag changes. Consumers pin immutable digests;
do not treat a mutable tag as an authenticity boundary. Published releases/assets
and version tags are retained without automated deletion/replacement. Enable
GitHub immutable releases where available as an additional repository control.
The same limitation applies to `latest`: prechecks and postchecks are not an
atomic compare-and-swap. Another writer can race them or modify a tag after the
run; GitHub release edits can also race the ordering check. Exclusive writer and
release permissions are required, and no algorithm here can guarantee ordering
against such external changes. Verify signed inventory and pin the digest.

## Pull, verify, mirror and disconnect

Registry credentials are independent of GitStore API/Git credentials. Public
GHCR packages permit anonymous pulls. For private packages, use a registry
credential with `read:packages` and any required organization SSO authorization
(GitHub documents PAT **classic** support); use ORAS's credential store/login via
stdin, never a token in command arguments or a GitStore bearer token:

```sh
oras login ghcr.io --username "$REGISTRY_USER" --password-stdin < /secure/path/registry-token
```

Download the release assets to a fresh directory (GitHub authentication is
needed for private releases), check `SHA256SUMS`, and verify producer provenance:

```sh
set -e
gh release download v0.1.0 --repo gitstore-dev/data --dir ./data-v0.1.0
cd data-v0.1.0
shasum -a 256 -c SHA256SUMS
for artifact in release.json SHA256SUMS gitstore-categories-*.tar.gz gitstore-categories-*.oci.json gitstore-rbac-*.tar.gz gitstore-rbac-*.oci.json; do
  gh attestation verify "$artifact" --bundle provenance.jsonl --repo gitstore-dev/data \
    --signer-workflow gitstore-dev/data/.github/workflows/release.yml \
    --source-ref refs/heads/main --predicate-type https://slsa.dev/provenance/v1 \
    --deny-self-hosted-runners
done
```

Hashes alone do not authenticate the producer. For fully disconnected signature
verification, provision GitHub CLI's trusted roots in advance (`gh attestation
trusted-root`, then `--custom-trusted-root`); preserve the proof alongside the
assets. Repository/owner identity is checked as recorded at signing; do not
silently transfer trust to a renamed/reused repository name.

After verifying the release inventory, select starter by default and use its
**manifest** digest for OCI retrieval:

```sh
manifest_digest="$(jq -r '.selections[] | select(.selection == "starter") | .oci_manifest.digest' release.json)"
oras pull "ghcr.io/gitstore-dev/category@$manifest_digest" --output ./pulled
```

Use the separate `archive.digest` from that same selection when verifying
`pulled/seed.tar.gz` or the downloaded release `.tar.gz` with the
[offline bundle verifier](seed-bundle-v2.md). A manifest digest is not an archive
checksum. Target namespace-inference/API capability checks remain prerequisites
before seeding; this workflow does not establish target readiness or capacity.

ORAS can copy the artifact to an operator-owned mirror or offline OCI layout:

```sh
oras cp "ghcr.io/gitstore-dev/category@$manifest_digest" "$MIRROR/category:0.1.0-starter"
oras resolve "$MIRROR/category:0.1.0-starter"  # must equal manifest_digest
oras cp --to-oci-layout "ghcr.io/gitstore-dev/category@$manifest_digest" ./offline-layout:0.1.0-starter
```

Transport that layout directory and the nine release assets/proof via the
operator's offline channel. Copying manifests without mutation preserves their
digests. Provenance is distributed as a release sidecar, **not** an OCI referrer;
copy it separately. Offline users may consume the archive directly or mirror
the layout with `oras cp --from-oci-layout`. ORAS/GitHub CLI and producer helper
binaries are operator/release tools, never bundled in core GitStore services.

## Rehearsal and test limits

`python -m unittest discover -s tests` exercises publication state, policy,
partial uploads, asset/tag conflicts and required proof/checksums with small
generated text-defined fixtures. It does not build full bundles or start services
in ordinary PR CI. The release helper can be built independently:

```sh
GOWORK=off go -C tools/registry build -mod=readonly -o /tmp/seed-registry .
```

For a disposable rehearsal, start an owned `registry:3.0.0` container bound only
to loopback, then run the command below with its mapped port and a fresh registry
repository. Stop/remove that exact container afterwards; use no retained volume:

```sh
python tests/rehearse_publication.py --registry-helper /tmp/seed-registry \
  --registry 127.0.0.1:5000/rehearsal/data
```

The rehearsal uses the native ORAS SDK against a real disposable OCI registry
and the production REST adapter against a loopback GitHub Releases protocol
stub. It verifies upload/readback equivalence, lost responses, exact retry reuse,
finalization, digest conflicts, 401 denial and checksum tampering. Its provenance
is explicitly synthetic. Real GitHub OIDC signing, environment permissions and
GHCR organization access require the first approved dispatch; they are not
claimed as locally exercised. No live release is published by these tests.

The optional `PublishedV020OfflineResumeTests` replays the **actual** published
`v0.2.0` bytes without retaining its archives in Git. Its fixture pins the
tagged source commit, its RBAC source lock selection, and SHA-256/size of every
release asset. To run it offline, provide a local Git checkout containing
`v0.2.0` and `origin/main`, plus a directory with all nine assets from that
release. Provision those caches once (these commands require network access):

```sh
SOURCE="$HOME/.cache/gitstore-data/v020-source"
ASSETS="$HOME/.cache/gitstore-data/v020-assets"
mkdir -p "$(dirname "$SOURCE")" "$ASSETS"
git clone --filter=blob:none --no-checkout https://github.com/gitstore-dev/data.git "$SOURCE"
git -C "$SOURCE" fetch origin +refs/heads/main:refs/remotes/origin/main
git -C "$SOURCE" fetch origin tag v0.2.0
for path in datasets/definitions.json datasets/selections.lock.json version.txt \
  .release-please-manifest.json source.lock.json release-format.json \
  datasets/rbac-demo.lock.json datasets/rbac-demo.json; do
  git -C "$SOURCE" show 99dc78758964952d3c1b5f8b5caa7ab34dc3a558:"$path" >/dev/null
done
gh release download v0.2.0 --repo gitstore-dev/data --dir "$ASSETS"
```

Then run the replay with those local caches only:

```sh
SOURCE="$HOME/.cache/gitstore-data/v020-source"
ASSETS="$HOME/.cache/gitstore-data/v020-assets"
GITSTORE_DATA_V020_SOURCE_REPO="$SOURCE" \
GITSTORE_DATA_V020_ASSETS="$ASSETS" \
  python -m unittest discover -s tests -p test_releases.py
```

The test itself performs no network or registry calls; the pinned asset verifier
checks byte identity (including `provenance.jsonl`) while the GitHub/registry
adapters are local fakes. This is a digest-pinned published-release resume
regression, not a replacement for cryptographic attestation verification.
Acquisition and cryptographic verification of the released provenance remain
separate steps.
