#!/usr/bin/env bash
# Resolve and validate the release identity for .forgejo/workflows/release.yml.
#
# Usage: check-release-identity.sh
#
# Environment:
#   RELEASE_EVENT_NAME    push or workflow_dispatch
#   RELEASE_REF           full ref that triggered the workflow (github.ref)
#   RELEASE_DISPATCH_TAG  optional existing v* tag selected for a manual rebuild
#   RELEASE_MASTER_REF    branch ref the tagged commit must belong to
#                         (default: refs/remotes/origin/master)
#   GITHUB_OUTPUT         optional; receives tag, version, commit, prerelease
#   GITHUB_ENV            optional; receives RELEASE_TAG, RELEASE_VERSION,
#                         RELEASE_COMMIT
#
# On success the checked-out HEAD is the tagged commit. Any mismatch exits
# non-zero so the workflow fails before building or publishing anything.
set -Eeuo pipefail

fail() {
    echo "release identity check failed: $*" >&2
    exit 1
}

EVENT="${RELEASE_EVENT_NAME:-}"
REF="${RELEASE_REF:-}"
DISPATCH_TAG="${RELEASE_DISPATCH_TAG:-}"
MASTER_REF="${RELEASE_MASTER_REF:-refs/remotes/origin/master}"

case "$EVENT" in
    push)
        [[ -z "$DISPATCH_TAG" ]] || fail "a dispatch tag is only valid for workflow_dispatch"
        TAG="$REF"
        ;;
    workflow_dispatch)
        if [[ -n "$DISPATCH_TAG" ]]; then
            TAG="$DISPATCH_TAG"
        else
            TAG="$REF"
        fi
        ;;
    *)
        fail "unsupported event: ${EVENT:-<unset>}"
        ;;
esac

TAG="${TAG#refs/tags/}"
[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-rc[1-9][0-9]*)?$ ]] ||
    fail "release tag must be vX.Y.Z or vX.Y.Z-rcN, got: ${TAG:-<unset>} (dispatch the manual rebuild on the tag, or supply it as the tag input)"
VERSION="${TAG#v}"

git rev-parse -q --verify "refs/tags/${TAG}" >/dev/null ||
    fail "tag ${TAG} does not exist in this repository"
TAG_TYPE="$(git cat-file -t "refs/tags/${TAG}")"
TAG_COMMIT="$(git rev-parse "refs/tags/${TAG}^{commit}")"

if [[ -n "$DISPATCH_TAG" && "$EVENT" == "workflow_dispatch" ]]; then
    git checkout --quiet --detach "$TAG_COMMIT"
fi

HEAD_COMMIT="$(git rev-parse HEAD)"
[[ "$HEAD_COMMIT" == "$TAG_COMMIT" ]] ||
    fail "checked-out commit ${HEAD_COMMIT} is not the commit ${TAG_COMMIT} tagged by ${TAG}"

[[ -z "$(git status --porcelain=v1 --untracked-files=all)" ]] ||
    fail "working tree is not clean"

# The tagged commit must be on master.
git rev-parse -q --verify "${MASTER_REF}^{commit}" >/dev/null ||
    fail "master ref ${MASTER_REF} is not available"
git merge-base --is-ancestor "$TAG_COMMIT" "$MASTER_REF" ||
    fail "tagged commit ${TAG_COMMIT} is not on ${MASTER_REF}"

# Tag signature: reported, never blocking. Verification needs the signer's
# public key in the runner's allowed-signers file, which is not guaranteed.
if [[ "$TAG_TYPE" != "tag" ]]; then
    echo "::warning::${TAG} is a lightweight tag; release tags are expected to be signed annotated tags"
elif git cat-file tag "$TAG" | grep -q -- '-----BEGIN SSH SIGNATURE-----\|-----BEGIN PGP SIGNATURE-----'; then
    if git verify-tag "$TAG" >/dev/null 2>&1; then
        echo "tag_signature=verified"
    else
        echo "::warning::could not verify the signature on ${TAG} in this runner (not blocking)"
        echo "tag_signature=signed-unverified"
    fi
else
    echo "::warning::${TAG} is an annotated tag without a signature"
    echo "tag_signature=unsigned"
fi

# Debian changelog version, for example 3.1.1-1 or 3.0.0~rc1-1.
DEB_VERSION="$(dpkg-parsechangelog -SVersion)"
DEB_UPSTREAM="${DEB_VERSION%%-*}"
SOURCE_VERSION="${DEB_UPSTREAM//\~/-}"
[[ "$VERSION" == "$SOURCE_VERSION" ]] ||
    fail "tag ${TAG} does not match debian/changelog version ${DEB_VERSION} (application version ${SOURCE_VERSION})"
[[ "$(dpkg-parsechangelog -SDistribution)" == "noble" ]] ||
    fail "debian/changelog distribution must be noble"

# CHANGELOG.md must have a section for this version.
grep -Eq "^## \[${VERSION//./\.}\]( |$)" CHANGELOG.md ||
    fail "CHANGELOG.md has no ## [${VERSION}] section"

# Release notes: the versioned file when present, otherwise the CHANGELOG section.
NOTES="docs/releases/v${VERSION}.md"
if [[ -f "$NOTES" ]]; then
    grep -Fq "# Activity-Relay v${VERSION}" "$NOTES" ||
        fail "${NOTES} does not start with '# Activity-Relay v${VERSION}'"
    grep -Fq -- "- Application version: \`${VERSION}\`" "$NOTES" ||
        fail "${NOTES} does not record '- Application version: \`${VERSION}\`'"
    grep -Fq -- "- Debian package version: \`${DEB_VERSION}\`" "$NOTES" ||
        fail "${NOTES} does not record '- Debian package version: \`${DEB_VERSION}\`'"
    NOTES_SOURCE="$NOTES"
else
    NOTES_SOURCE="CHANGELOG.md ## [${VERSION}]"
fi

# Image references name the stable release. A release candidate may leave them
# on the previous stable image, so they are only enforced for stable tags.
if [[ "$VERSION" != *-rc* ]]; then
    image_tag() {
        sed -nE "$2" "$1" | head -n 1
    }
    ENV_TAG="$(image_tag .env.example 's|^ACTIVITY_RELAY_IMAGE=[^:[:space:]]+:([^[:space:]]+)$|\1|p')"
    COMPOSE_TAG="$(image_tag compose.yml 's|.*ACTIVITY_RELAY_IMAGE:-ghcr\.io/thystra/activity-relay:([^}[:space:]]+)\}.*|\1|p')"
    [[ "$ENV_TAG" == "$VERSION" ]] ||
        fail "tag ${TAG} does not match .env.example ACTIVITY_RELAY_IMAGE tag ${ENV_TAG:-<missing>}"
    [[ "$COMPOSE_TAG" == "$VERSION" ]] ||
        fail "tag ${TAG} does not match compose.yml image tag ${COMPOSE_TAG:-<missing>}"
fi

PRERELEASE=false
[[ "$VERSION" == *-rc* ]] && PRERELEASE=true

echo "release_tag=${TAG}"
echo "release_version=${VERSION}"
echo "release_commit=${TAG_COMMIT}"
echo "release_debian_version=${DEB_VERSION}"
echo "release_notes_source=${NOTES_SOURCE}"
echo "release_prerelease=${PRERELEASE}"

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    {
        echo "tag=${TAG}"
        echo "version=${VERSION}"
        echo "commit=${TAG_COMMIT}"
        echo "prerelease=${PRERELEASE}"
    } >>"$GITHUB_OUTPUT"
fi
if [[ -n "${GITHUB_ENV:-}" ]]; then
    {
        echo "RELEASE_TAG=${TAG}"
        echo "RELEASE_VERSION=${VERSION}"
        echo "RELEASE_COMMIT=${TAG_COMMIT}"
    } >>"$GITHUB_ENV"
fi
