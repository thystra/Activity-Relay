#!/usr/bin/env python3
"""Publish a released OCI archive to GHCR without rebuilding or changing it."""

import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tarfile
import time

REPOSITORY = "thystra/Activity-Relay"
IMAGE = "ghcr.io/thystra/activity-relay"
SOURCE = "https://github.com/thystra/Activity-Relay"
TAG_RE = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-rc[1-9][0-9]*)?")
INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}


class PublishError(Exception):
    pass


def run(args, check=True, input=None, env=None):
    result = subprocess.run(
        args, input=input, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if check and result.returncode != 0:
        # Never include input, which may contain the registry credential.
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise PublishError(f"{args[0]} {args[1]} failed ({result.returncode}): {detail}")
    return result


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_tag(tag):
    match = TAG_RE.fullmatch(tag or "")
    if not match or len(tag) - 1 > 128:
        raise PublishError(f"release tag must be vX.Y.Z or vX.Y.Z-rcN, got: {tag!r}")
    return match


def selected_tag(env):
    event = env.get("GITHUB_EVENT_NAME")
    if event == "release":
        tag = env.get("EVENT_RELEASE_TAG", "")
    elif event == "workflow_dispatch":
        tag = env.get("DISPATCH_TAG", "")
    else:
        raise PublishError(f"unsupported event: {event!r}")
    parse_tag(tag)
    return tag


def gh(env, args):
    token = env.get("GITHUB_TOKEN", "")
    if not token:
        raise PublishError("GITHUB_TOKEN is required")
    child = dict(env)
    child.pop("GH_HOST", None)
    child.pop("GH_ENTERPRISE_TOKEN", None)
    child["GH_TOKEN"] = token
    return run(["gh", *args], env=child).stdout.decode("utf-8")


def release(env, tag):
    data = json.loads(gh(env, [
        "api", "--hostname", "github.com",
        f"repos/{REPOSITORY}/releases/tags/{tag}",
    ]))
    if data.get("tag_name") != tag:
        raise PublishError(f"GitHub returned a release for a different tag than {tag}")
    if data.get("draft"):
        raise PublishError(f"GitHub release {tag} is still a draft")
    return data


def asset_name(tag):
    parse_tag(tag)
    return f"activity-relay_{tag[1:]}_linux_amd64_arm64.oci.tar"


def verify_checksum(directory, name):
    directory = pathlib.Path(directory)
    sums = (directory / "SHA256SUMS").read_text(encoding="utf-8")
    matches = []
    for line in sums.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
        if not match:
            raise PublishError(f"invalid SHA256SUMS line: {line!r}")
        if match.group(2) == name:
            matches.append(match.group(1))
    if len(matches) != 1:
        raise PublishError(f"SHA256SUMS must contain exactly one checksum for {name}")
    actual = file_sha256(directory / name)
    if actual != matches[0]:
        raise PublishError(f"checksum mismatch for {name}: expected {matches[0]}, got {actual}")
    print(f"{name}: SHA256 checksum verified", flush=True)
    return actual


def inspect_archive(path, tag):
    version = tag[1:]
    with tarfile.open(path, "r:") as archive:
        def read_member(name):
            member = archive.getmember(name)
            if not member.isfile():
                raise PublishError(f"OCI archive member is not a regular file: {name}")
            with archive.extractfile(member) as f:
                return f.read()

        def blob(descriptor):
            d = descriptor.get("digest", "")
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", d):
                raise PublishError(f"unsupported OCI digest: {d!r}")
            name = "blobs/sha256/" + d.split(":", 1)[1]
            data = read_member(name)
            if digest(data) != d or len(data) != descriptor.get("size"):
                raise PublishError(f"OCI blob does not match its descriptor: {d}")
            return data

        root = json.loads(read_member("index.json"))
        entries = root.get("manifests", [])
        if len(entries) != 1:
            raise PublishError("OCI archive must contain exactly one multi-architecture index")
        entry = entries[0]
        if entry.get("mediaType") not in INDEX_TYPES:
            raise PublishError("OCI archive does not contain a multi-architecture index")
        ref = entry.get("annotations", {}).get("org.opencontainers.image.ref.name")
        if ref != version:
            raise PublishError(f"OCI archive reference is {ref!r}, expected {version!r}")
        index = json.loads(blob(entry))
        platforms = set()
        for descriptor in index.get("manifests", []):
            manifest = json.loads(blob(descriptor))
            config = json.loads(blob(manifest["config"]))
            for layer in manifest.get("layers", []):
                blob(layer)
            platform = descriptor.get("platform", {})
            key = (platform.get("os"), platform.get("architecture"))
            if key in {("linux", "amd64"), ("linux", "arm64")}:
                platforms.add(key)
                labels = (config.get("config") or {}).get("Labels") or {}
                source = labels.get("org.opencontainers.image.source")
                if source != SOURCE:
                    print(
                        f"::warning::{key[0]}/{key[1]} image source label is {source!r}, "
                        f"expected {SOURCE}. The released bytes are unchanged; "
                        "check the package's repository link in GitHub package settings.",
                        flush=True,
                    )
        missing = {("linux", "amd64"), ("linux", "arm64")} - platforms
        if missing:
            raise PublishError(f"OCI archive is missing platforms: {sorted(missing)}")

    source = f"oci-archive:{path}:{version}"
    raw = run(["skopeo", "inspect", "--raw", source]).stdout
    if digest(raw) != entry["digest"]:
        raise PublishError("skopeo reads a different index from the OCI archive")
    return {"source": source, "digest": entry["digest"]}


def download(env, work):
    tag = selected_tag(env)
    name = asset_name(tag)
    work.mkdir(parents=True, exist_ok=True)
    wait = float(env.get("GHCR_ASSET_WAIT_SECONDS", "900"))
    poll = float(env.get("GHCR_ASSET_POLL_SECONDS", "15"))
    deadline = time.monotonic() + wait
    announced = False

    # The mirror creates the GitHub release before it uploads the assets.
    while True:
        rel = release(env, tag)
        uploaded = {a.get("name") for a in rel.get("assets", []) if a.get("state") == "uploaded"}
        if name in uploaded and "SHA256SUMS" in uploaded:
            for n in (name, "SHA256SUMS"):
                (work / n).unlink(missing_ok=True)
            gh(env, [
                "release", "download", tag,
                "--repo", f"github.com/{REPOSITORY}",
                "--dir", str(work),
                "--pattern", name,
                "--pattern", "SHA256SUMS",
                "--clobber",
            ])
            archive_sha = verify_checksum(work, name)
            break
        if time.monotonic() >= deadline:
            raise PublishError(f"timed out waiting for {name} and SHA256SUMS on GitHub release {tag}")
        if not announced:
            print(f"{tag}: waiting up to {int(wait)} seconds for release assets", flush=True)
            announced = True
        time.sleep(min(poll, max(0.0, deadline - time.monotonic())))

    info = inspect_archive(work / name, tag)
    state = {
        "tag": tag,
        "archive_sha256": archive_sha,
        "digest": info["digest"],
        "prerelease": bool("-" in tag or rel.get("prerelease")),
    }
    (work / "verified.json").write_text(json.dumps(state), encoding="utf-8")
    print(f"{tag}: archive index digest {info['digest']}", flush=True)


def destination_tags(env, tag, prerelease):
    match = parse_tag(tag)
    version = tag[1:]
    if prerelease or match.group(4):
        return [version]
    current = tuple(int(match.group(i)) for i in (1, 2, 3))
    pages = gh(env, [
        "api", "--hostname", "github.com", "--paginate",
        f"repos/{REPOSITORY}/releases?per_page=100",
        "--jq", '.[] | select(.draft == false and .prerelease == false) | .tag_name',
    ])
    stable = [current]
    for other in pages.splitlines():
        m = TAG_RE.fullmatch(other.strip())
        if m and not m.group(4):
            stable.append(tuple(int(m.group(i)) for i in (1, 2, 3)))

    tags = [version]
    minor = f"{current[0]}.{current[1]}"
    same_series = [v for v in stable if v[:2] == current[:2]]
    for alias, newest in ((minor, max(same_series)), ("latest", max(stable))):
        if current == newest:
            tags.append(alias)
        else:
            print(f"leaving {alias} unchanged because a newer stable release exists", flush=True)
    return tags


def remote_digest(tag, authfile, required=True):
    result = run([
        "skopeo", "inspect", "--raw", "--authfile", str(authfile),
        f"docker://{IMAGE}:{tag}",
    ], check=required)
    if result.returncode != 0:
        return None
    return digest(result.stdout)


def publish(env, work):
    tag = selected_tag(env)
    name = asset_name(tag)
    state = json.loads((work / "verified.json").read_text(encoding="utf-8"))
    if state.get("tag") != tag:
        raise PublishError("verified archive belongs to a different release tag")
    # Recheck immediately before any registry login or write.
    if verify_checksum(work, name) != state["archive_sha256"]:
        raise PublishError("archive changed after verification")
    info = inspect_archive(work / name, tag)
    expected = info["digest"]
    if expected != state["digest"]:
        raise PublishError("archive index changed after verification")

    tags = destination_tags(env, tag, state["prerelease"])
    token = env.get("GITHUB_TOKEN", "")
    if not token:
        raise PublishError("GITHUB_TOKEN is required")
    actor = env.get("GITHUB_ACTOR") or "github-actions"
    authfile = work / "auth.json"
    authfile.unlink(missing_ok=True)
    try:
        fd = os.open(authfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            # skopeo login cannot read an empty authentication file.
            f.write('{"auths": {}}\n')
        run([
            "skopeo", "login", "--authfile", str(authfile),
            "--username", actor, "--password-stdin", "ghcr.io",
        ], input=(token + "\n").encode())

        existing = remote_digest(tags[0], authfile, required=False)
        if existing is not None and existing != expected:
            raise PublishError(
                f"{IMAGE}:{tags[0]} already contains {existing}, but the release contains {expected}; "
                "refusing to replace a published version"
            )
        for image_tag in tags:
            current = existing if image_tag == tags[0] else remote_digest(image_tag, authfile, required=False)
            target = f"{IMAGE}:{image_tag}"
            if current == expected:
                print(f"{target} already contains {expected}", flush=True)
            else:
                print(f"copying released image to {target}", flush=True)
                result = run([
                    "skopeo", "copy", "--all", "--preserve-digests",
                    "--retry-times", "3",
                    "--dest-authfile", str(authfile),
                    info["source"], f"docker://{target}",
                ], check=False)
                print(result.stdout.decode("utf-8", "replace"), end="", flush=True)
                print(result.stderr.decode("utf-8", "replace"), end="", file=sys.stderr, flush=True)
                if result.returncode != 0:
                    raise PublishError(f"copying to {target} failed ({result.returncode})")
            published = remote_digest(image_tag, authfile)
            if published != expected:
                raise PublishError(f"{target} has digest {published}, expected {expected}")
            print(f"verified {target}@{published}", flush=True)
    finally:
        authfile.unlink(missing_ok=True)

    summary = env.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### Published {tag} to GitHub Container Registry\n\n")
            for image_tag in tags:
                f.write(f"- {IMAGE}:{image_tag} — {expected}\n")


def main():
    env = dict(os.environ)
    try:
        if env.get("GITHUB_REPOSITORY") != REPOSITORY:
            raise PublishError(f"this workflow only publishes from {REPOSITORY}")
        if len(sys.argv) != 2 or sys.argv[1] not in ("validate", "download", "publish"):
            raise PublishError("usage: publish-ghcr.py validate|download|publish")
        if sys.argv[1] == "validate":
            print(f"release tag: {selected_tag(env)}")
            return 0
        work = pathlib.Path(env["RUNNER_TEMP"]) / "ghcr-publish"
        if sys.argv[1] == "download":
            download(env, work)
        else:
            publish(env, work)
        return 0
    except (PublishError, OSError, ValueError, KeyError, TypeError, tarfile.TarError) as error:
        print(f"::error::GHCR publication failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
