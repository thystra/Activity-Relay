# Releasing the maintained fork

Forgejo at `https://forgejo.argentwolf.org/alan/activity-relay` is the
repository and release authority. GitHub is a downstream public mirror and
independent-validation surface; mirrored commits or tags must not cause GitHub
to publish release artifacts or mutable container tags. The only publishing
GitHub workflow copies an already released container image to GitHub Container
Registry; see [GitHub Container Registry](#github-container-registry).

The GitHub release workflow is deliberately manual and validation-only.
Forgejo owns the canonical release build and publication. Pushing a signed
version tag (`vX.Y.Z` or `vX.Y.Z-rcN`) to Forgejo runs the **Canonical
Release** workflow, which checks the tag, re-runs the release validation, builds
the canonical artifact set, and publishes the Forgejo release with those
artifacts. Do not push a release tag merely to exercise the workflow.

## Version and tag policy

- Patch release: backward-compatible fixes, for example `2.5.1`.
- Minor release: backward-compatible features, for example `2.6.0`.
- Major release: incompatible configuration, API, storage, protocol, or
  identity changes.
- Release candidate: append `-rcN`, for example `v2.6.0-rc1`.

Prerelease tags publish only their complete prerelease container tag. They do
not move `latest`, major, or major/minor tags.

The workflow derives the Debian version series from the tag and preserves the
top changelog version when it already belongs to that series. Debian packaging
metadata and application identity are intentionally distinct: Debian revisions
and prerelease ordering syntax must never leak into `relay --version`,
`/status.json`, or `activity_relay_build_info`. The stable `v3.0.0` release uses:

```text
3.0.0-1
```

A future prerelease such as `v2.6.0-rc1` uses a Debian series such as
`2.6.0~rc1-1`. If the top changelog entry does not match the tag series, the
workflow starts that series at Debian revision `-1`.

Release filenames replace `~` with `-` in public artifact filenames; the
package's internal Debian version is unchanged.

## Release checklist

1. Work from a clean `master` branch.
2. Review `AGENTS.md`, `ARCHITECTURE.md`, and `TODO.md`.
3. Update `CHANGELOG.md`, `readme.md`, affected deployment documentation, and
   the versioned release notes under `docs/releases/`.
4. Confirm no local notes, generated packages, suspicious filenames, or
   machine-specific paths are tracked.
5. Validate the Compose preflight behavior with missing, directory-valued,
   and valid `actor.pem` files.
6. Run `gofmt` on changed Go files.
7. Run `go vet ./...`.
8. Run Redis-backed `go test -count=1 -p 1 ./...`.
9. Run Redis-backed `go test -race -count=1 -p 1 ./...`.
10. Run `python3 -m unittest discover -s contrib/web -p 'test_*.py'`.
11. Run `python3 -m unittest discover -s contrib/ops -p 'test_*.py'`.
12. Validate the Caddy example when it changes.
13. Run `git diff --check`.
14. Build the local container and verify:
    - `/usr/bin/relay`;
    - `/usr/share/activity-relay/web/build-site.py`;
    - the compiled version string.
15. Build the native Debian package, require the intended `noble` distribution
    in the `.changes` metadata, and run Lintian error validation on the binary
    `.deb`.
16. Smoke-test `/actor`, `/nodeinfo/2.1`, and `/status.json`.
17. Complete the applicable container and native-package matrix in
    `docs/INTEGRATION-TESTING.md`, retaining external evidence for the exact
    commit and artifacts.
18. For task-transport changes, run the interruption matrix and confirm:
    - queued work survives pre-claim downtime;
    - graceful shutdown completes and acknowledges active work;
    - lease expiry recovers work after abrupt termination;
    - remote success followed by local pre-acknowledgement failure produces the
      expected at-least-once duplicate rather than silent loss;
    - delayed retries survive worker downtime; and
    - final ready, delayed, claim-payload, and claim-lease state is empty.
19. Confirm the exact Machinery pseudo-version and commit in `go.mod` match the
    revision covered by local, CI, container, and package evidence.
20. For publisher/fan-out changes, verify a real accepted publisher activity
    reaches a receiving server.
21. Before stable promotion from a release candidate, complete a production soak
    of the exact candidate application code. Classify every observed failure as
    release-caused, receiver-caused, or environmental, and retain the evidence
    outside the public repository.
22. Commit and push the release preparation to the authoritative Forgejo
    repository.
23. Merge the release preparation into `master` and confirm that the Forgejo
    push CI passed on the merged commit.
24. Create and push the signed annotated tag on the merged `master` commit (see
    [Tag the release commit](#tag-the-release-commit)). The tag push runs the
    canonical release workflow, which builds and publishes the release.
25. Verify the canonical published release, checksums, package metadata, packaged
    examples, container manifests, and downstream mirror propagation.

## Local validation

Use a disposable Redis instance:

```bash
docker rm -f activity-relay-release-test-redis \
  >/dev/null 2>&1 || true

docker run \
  --detach \
  --rm \
  --name activity-relay-release-test-redis \
  --publish 127.0.0.1:6381:6379 \
  redis:7-alpine

until docker exec activity-relay-release-test-redis redis-cli ping |
  grep -qx PONG
do
  sleep 1
done

REDIS_URL='redis://127.0.0.1:6381' \
  go test -count=1 -p 1 ./...

REDIS_URL='redis://127.0.0.1:6381' \
  go test -race -count=1 -p 1 ./...

go vet ./...

python3 -m unittest discover \
  -s contrib/web \
  -p 'test_*.py'

python3 -m unittest discover \
  -s contrib/ops \
  -p 'test_*.py'

docker run --rm \
  --volume "$PWD/contrib/caddy/Caddyfile.example:/etc/caddy/Caddyfile:ro" \
  caddy:2.11.2-alpine \
  caddy validate \
    --config /etc/caddy/Caddyfile \
    --adapter caddyfile

docker rm -f activity-relay-release-test-redis
```

Build and inspect the container using the application version represented by
the current Debian changelog entry:

```bash
DEB_VERSION="$(dpkg-parsechangelog -SVersion)"
APP_VERSION="${DEB_VERSION%%-*}"
APP_VERSION="${APP_VERSION//\~/-}"

ACTIVITY_RELAY_VERSION="$APP_VERSION" \
docker compose \
  -f compose.yml \
  -f compose.build.yml \
  build

docker run \
  --rm \
  activity-relay:local \
  --version

docker run \
  --rm \
  --entrypoint /bin/sh \
  activity-relay:local \
  -c '
    test -x /usr/bin/relay
    test -f /usr/share/activity-relay/web/build-site.py
    test -f /usr/share/activity-relay/web/site.json.example
    test -x /usr/bin/activity-relay-resource-guard
    test -x /usr/lib/activity-relay/resource-guard.py
  '
```

Build and inspect the Debian package:

```bash
DEB_VERSION="$(dpkg-parsechangelog -SVersion)"
DEB_UPSTREAM="${DEB_VERSION%-*}"
APP_VERSION="${DEB_UPSTREAM//\~/-}"
ARCH="$(dpkg --print-architecture)"

dpkg-buildpackage \
  --build=binary \
  --no-sign

changes="../activity-relay_${DEB_VERSION}_${ARCH}.changes"
package="../activity-relay_${DEB_VERSION}_${ARCH}.deb"

grep --quiet '^Distribution: noble$' "$changes"
lintian --fail-on error "$package"

extract="$(mktemp -d)"
trap 'rm -rf "$extract"' EXIT
dpkg-deb -x "$package" "$extract"
test "$("$extract/usr/bin/relay" --version)" = "relay version $APP_VERSION"
```

## Canonical release

Pushing a signed version tag to Forgejo runs
`.forgejo/workflows/release.yml` (**Canonical Release**). Before building, the
workflow fails without publishing anything unless all of these hold:

- the tag is `vX.Y.Z` or `vX.Y.Z-rcN`;
- the checked-out commit is the commit the tag points to, and the working tree
  is clean;
- the tagged commit is on `master`;
- the tag version matches the application version in `debian/changelog`, and
  the changelog distribution is `noble`;
- `CHANGELOG.md` has a `## [X.Y.Z]` section for the version;
- when `docs/releases/vX.Y.Z.md` exists, it records both:

  ```text
  - Application version: `X.Y.Z` or `X.Y.Z-rcN`
  - Debian package version: `X.Y.Z-1` or `X.Y.Z~rcN-1`
  ```

- for a stable tag, the image tags in `.env.example` and `compose.yml` match
  the version. Release candidates may leave those references on the previous
  stable image.

The tag signature is checked and reported in the workflow log, but a signature
that cannot be verified in the runner does not block the release.

The workflow then re-runs the release validation (formatting, `go vet`, the
Redis-backed Go and race suites, and the Python tests), validates the Caddy
example, builds the Debian package, CycloneDX SBOM, and multi-architecture OCI
archive, checks that both `linux/amd64` and `linux/arm64` images report the
release version, and wraps the result in one deterministic
`activity-relay-canonical.tar`, which is retained as a workflow artifact for 30
days.

Finally it publishes the Forgejo release for the tag. The release body is
`docs/releases/vX.Y.Z.md` when that file exists, otherwise the matching
`CHANGELOG.md` section. Release candidates are marked as prereleases. The
release assets are the canonical `public/` files, the same set published for
3.0.0 through 3.1.0:

```text
BUILD-METADATA.txt
RELEASE-NOTES.md
SHA256SUMS
activity-relay_<debian-version>_amd64.deb
activity-relay_<version>_amd64.cdx.json
activity-relay_<version>_linux_amd64_arm64.oci.tar
```

The assets are taken from the re-extracted and checksum-verified canonical tar.
Publication is idempotent: re-running the workflow for the same tag updates the
existing release, keeps assets whose content is unchanged, and replaces changed
or unexpected assets. The workflow never creates a tag. It publishes the
container image as the OCI archive asset and does not push images to a
container registry.

Publication uses the automatic Forgejo Actions token (`github.token`), which
has write access to this repository. No additional repository secret is
required.

To rebuild and republish an existing tag, for example after a transient runner
failure, re-run the failed workflow run, or dispatch **Canonical Release** on
the tag, or dispatch it on `master` with the `tag` input set to the existing
tag.

Forgejo's outer Actions artifact wrapper is transport only. It may rewrite ZIP
entry timestamps and other metadata, so it is not a release identity or checksum
authority. The deterministic tar carrier sorts members, normalizes UID/GID to
zero, and sets member mtimes to the `source_date_epoch` already recorded in
`public/BUILD-METADATA.txt`. Existing file modes are preserved. The workflow
builds the carrier twice and requires byte identity before upload; the packaging
script re-extracts the carrier and revalidates `public/SHA256SUMS` before
returning success.

## Tag the release commit

After the release preparation is merged into `master` and its push CI has
passed, tag the merged `master` commit and push the tag to Forgejo:

```bash
git switch master
git pull --ff-only origin master

git tag -s vX.Y.Z -m 'Activity-Relay vX.Y.Z'
GIT_SSH_COMMAND='ssh -o IdentitiesOnly=yes -i ~/.ssh/id_ed25519' \
  git push origin vX.Y.Z
```

The tag push builds and publishes the release. Watch the **Canonical Release**
run in Forgejo Actions, then verify the published release.

Promote a validated release candidate by creating a new stable preparation
commit and a new stable `vX.Y.Z` tag. Never move or rename the published RC tag.
For a release candidate, use its complete `vX.Y.Z-rcN` tag and matching
versioned release-notes file. Do not move an already-published release tag;
correct mistakes with another release candidate or patch release.

## GitHub release mirror

Forgejo remains the release-byte authority. After the Forgejo release is
published, the **Canonical Release** workflow copies it to the GitHub mirror
`thystra/Activity-Relay` with `scripts/release/mirror-release-to-github.py`.
The GitHub release gets the same release body, the same prerelease flag, and
the same assets. GitHub only receives copies; nothing is built on GitHub.

The mirror script:

- reads the published Forgejo release for the tag and downloads its assets,
  then checks that they match the release's `SHA256SUMS`;
- never creates a tag on GitHub. It waits up to 15 minutes for the Forgejo
  push mirror to deliver the tag, and checks that the GitHub tag resolves to
  the same commit as the Forgejo tag;
- creates the GitHub release for that existing tag, or updates it when it
  already exists. Assets whose content is identical are kept, changed assets
  are replaced, and unexpected assets are removed, so re-runs do not create
  duplicates. It then downloads the GitHub assets again and checks them
  against the Forgejo assets;
- marks `-rcN` releases as prereleases with `make_latest` set to `false`.

If the Forgejo Actions secret `GH_RELEASE_MIRROR_TOKEN` is not configured, the
mirror step prints a warning and succeeds without contacting GitHub; the
Forgejo release is unaffected. If the secret is configured and mirroring
fails, the step fails visibly. The Forgejo release has already been published
at that point; fix the cause and use the mirror-only mode below.

Creating a release through the API does not push commits or tags. The new
GitHub release starts the
[GitHub Container Registry](#github-container-registry) workflow, which copies
the released image without rebuilding it. The other GitHub workflows stay
validation-only.

### Secret setup

1. On GitHub, open **Settings**, **Developer settings**, **Personal access
   tokens**, **Fine-grained tokens**, and generate a new token:
   - Resource owner: `thystra`.
   - Repository access: **Only select repositories**, only
     `thystra/Activity-Relay`.
   - Repository permissions: **Contents: Read and write**. Leave the other
     permissions at their defaults.
   - Choose an expiration and note the renewal date.
2. In Forgejo, open `alan/activity-relay`, then **Settings**, **Actions**,
   **Secrets**, and add a repository secret named `GH_RELEASE_MIRROR_TOKEN`
   with the token as its value.

The token is only passed to the mirror step and is never printed.

### Service addresses

The mirror reads the Forgejo address from `FORGEJO_SERVER_URL` and
`FORGEJO_API_URL`, and the GitHub address only from
`GITHUB_MIRROR_API_URL` (default `https://api.github.com`) and
`GITHUB_MIRROR_UPLOAD_URL` (default `https://uploads.github.com`). The
release workflow sets all of these explicitly, together with
`FORGEJO_REPOSITORY`. The script ignores the runner's generic
`GITHUB_API_URL`, `GITHUB_UPLOAD_URL`, `GITHUB_SERVER_URL` and
`GITHUB_REPOSITORY` variables, because the Forgejo runner sets them to the
Forgejo instance.

Before sending any request, the script fails if the GitHub API or upload host
is the same as the Forgejo host, or if the Forgejo host is a GitHub host. Each
token is sent only to its own service. A redirect to another host, such as the
storage host that serves a GitHub asset, is followed without the token.

### Mirror an existing release (mirror only)

To copy an existing Forgejo release to GitHub without rebuilding or
republishing it, dispatch **Canonical Release** on `master` with:

```text
tag:         vX.Y.Z
mirror_only: true
```

This works for older tags, because the workflow definition comes from
`master`, and mirror-only mode checks the named tag itself rather than the
checked-out `master` commit. The same mode can be dispatched on the tag itself
with `mirror_only` set and `tag` left empty.

For `v3.1.1`, which was tagged before the mirror step existed, use the Forgejo
web UI after this change is merged: **Actions**, **Canonical Release**, **Run
workflow**, choose branch `master`, set `tag` to `v3.1.1`, enable
`mirror_only`, and run it. With an API token that can dispatch workflows, the
equivalent API call is:

```bash
curl --fail-with-body -X POST \
  -H "Authorization: token $FORGEJO_TOKEN" \
  -H "Content-Type: application/json" \
  --data '{"ref":"master","inputs":{"tag":"v3.1.1","mirror_only":true}}' \
  https://forgejo.argentwolf.org/api/v1/repos/alan/activity-relay/actions/workflows/release.yml/dispatches
```

## GitHub Container Registry

After Forgejo copies a release to GitHub, the GitHub **Publish container image
to GHCR** workflow (`.github/workflows/ghcr-publish.yml`) runs on the
`release: published` event. It runs only in `thystra/Activity-Relay`. The
Forgejo mirror creates GitHub releases with a personal access token, so this
event starts the workflow automatically. Updating an existing GitHub release,
for example by rerunning the mirror, does not start it again; use the manual
run below.

The mirror creates the GitHub release before uploading its assets, so the
workflow waits up to 15 minutes (`GHCR_ASSET_WAIT_SECONDS`) for
`activity-relay_<version>_linux_amd64_arm64.oci.tar` and `SHA256SUMS`.
It downloads both with the workflow's `GITHUB_TOKEN`, verifies the archive's
SHA-256 checksum and its OCI contents, and only then logs in to GHCR.

With `skopeo copy --all --preserve-digests`, the workflow copies the original
bytes without rebuilding. The archive's `index.json` contains one
multi-architecture index whose `org.opencontainers.image.ref.name` is the
version, for example `3.1.1`; both `linux/amd64` and `linux/arm64`, and their
attestations, are preserved. The published tags are:

- `ghcr.io/thystra/activity-relay:X.Y.Z`, always;
- `ghcr.io/thystra/activity-relay:X.Y`, for the newest stable release in that
  minor series;
- `ghcr.io/thystra/activity-relay:latest`, for the newest stable release.

Prereleases, including `vX.Y.Z-rcN`, publish only their complete version tag.
After each push, the workflow reads the registry back and fails unless the
published digest equals the archive's index digest. Rerunning is safe: tags
that already contain the same digest are left unchanged. The workflow refuses
to replace an existing `X.Y.Z` container tag with a different image.

The workflow uses the built-in `GITHUB_TOKEN` with `contents: read` and
`packages: write`; no additional secret is needed. It never changes the image
bytes to add labels. Future images built from this Dockerfile include the
static source label for the public GitHub mirror; earlier releases such as
`v3.1.1` do not have it. If an image lacks the
`org.opencontainers.image.source` label, it logs a warning and continues.

### Package visibility and access

The existing `ghcr.io/thystra/activity-relay` package is already public and
linked to
[thystra/Activity-Relay](https://github.com/thystra/Activity-Relay/pkgs/container/activity-relay).
Before relying on the first run, check that the package settings still show
this.

Normally, the first push creates a new container package as **private**. If
the package is private or unlinked, open the package on GitHub
(`https://github.com/thystra?tab=packages`, then `activity-relay`):

1. Choose **Connect your repository** on the package page and select
   `thystra/Activity-Relay`.
2. Open **Package settings**, then **Danger Zone**, **Change visibility**, and
   choose **Public** so that users can pull the image without signing in.
3. If the workflow fails with a denied or unauthorized error when pushing,
   open **Package settings**, **Manage Actions access**, add
   `thystra/Activity-Relay`, and give it the **Write** role. Then rerun the
   workflow manually.

### Publish or republish an image manually

Automatic runs use the workflow in the released commit. `v3.1.1` was tagged
and mirrored before this workflow existed, so publish its image manually.
The same procedure reruns any release whose GitHub release and assets exist.

1. Merge the workflow change and wait for Forgejo's push mirror to deliver
   `master` to GitHub. Confirm that the GitHub release for the tag exists;
   if it does not, use the mirror-only mode above first.
2. On GitHub, open `thystra/Activity-Relay`, **Actions**, **Publish container
   image to GHCR**, and choose **Run workflow**.
3. Select branch `master`, set `tag` to `v3.1.1`, and run it.

With the GitHub CLI:

```bash
gh workflow run ghcr-publish.yml --repo thystra/Activity-Relay --ref master -f tag=v3.1.1
```

Then check the image:

```bash
docker pull ghcr.io/thystra/activity-relay:3.1.1
```

## Current workflow behavior

Forgejo push and pull-request CI is authoritative for source validation. It
runs the serialized Redis-backed Go and race suites, Python tests, container and
Caddy validation, and Debian package build/lint checks on the managed Forgejo
runner pool.

The GitHub mirror retains independent source/container validation. Its former
release workflow is manual and validation-only: it may validate an existing tag
and retain ephemeral Actions artifacts, but it does not create GitHub Releases,
push container images, or move mutable container tags. The separate
`.github/workflows/ghcr-publish.yml` copies released images to GHCR as
described above.

`.forgejo/workflows/release.yml` is the canonical release workflow. A `v*` tag
push, or a manual dispatch on an existing tag, checks the tag against the
repository version and `master`; re-runs source/package/container validation;
emits one checksummed Debian package, CycloneDX SBOM, multi-architecture OCI
archive, release-note copy, build metadata, and retained evidence tree; wraps
that tree in one deterministic metadata-preserving tar carrier; and publishes
the Forgejo release with the canonical public assets, then copies that
release to the GitHub mirror. Current releases protect
canonical file metadata from the Forgejo artifact transport layer.

## Smoke tests

```bash
curl --fail --silent --show-error \
  http://127.0.0.1:8080/actor \
  >/dev/null

curl --fail --silent --show-error \
  http://127.0.0.1:8080/nodeinfo/2.1 \
  >/dev/null

curl --fail --silent --show-error \
  http://127.0.0.1:8080/status.json |
python3 -m json.tool
```
