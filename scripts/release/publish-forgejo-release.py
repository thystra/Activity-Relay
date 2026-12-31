#!/usr/bin/env python3
"""Publish the canonical release assets to the Forgejo release for a tag.

Usage: publish-forgejo-release.py

Environment:
  RELEASE_TAG          existing tag, for example v3.1.1
  RELEASE_PUBLIC_DIR   directory holding the canonical public/ assets
  RELEASE_NOTES_FILE   Markdown release notes used as the release body
  FORGEJO_TOKEN        token with write access (the automatic Actions token)
  GITHUB_SERVER_URL    Forgejo base URL (default https://forgejo.argentwolf.org)
  GITHUB_REPOSITORY    owner/repo (default alan/activity-relay)
  FORGEJO_API_URL      optional full API base, overrides GITHUB_SERVER_URL

The release is created when missing and updated otherwise, so a re-run never
creates a duplicate release. Assets whose content already matches are kept;
assets with different content or unexpected names are replaced. The tag itself
is never created: it must already exist.
"""
import hashlib
import json
import mimetypes
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid



def fail(message: str) -> "None":
    print(f"release publication failed: {message}", file=sys.stderr)
    sys.exit(1)


class Api:
    def __init__(self, base: str, repo: str, token: str) -> None:
        self.base = base.rstrip("/") + "/repos/" + repo
        self.token = token

    def request(self, method: str, path: str, body=None, headers=None, ok=(200, 201, 204)):
        url = self.base + path
        data = None
        hdrs = {"Authorization": "token " + self.token, "Accept": "application/json"}
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        elif body is not None:
            data = body
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                payload = resp.read()
                return resp.status, (json.loads(payload) if payload else None)
        except urllib.error.HTTPError as err:
            payload = err.read()
            if err.code in ok:
                return err.code, None
            try:
                detail = json.loads(payload).get("message", "")
            except Exception:
                detail = payload[:200].decode(errors="replace")
            fail(f"{method} {path} returned HTTP {err.code}: {detail}")
        except urllib.error.URLError as err:
            fail(f"{method} {path} failed: {err.reason}")

    def get_optional(self, path: str):
        url = self.base + path
        req = urllib.request.Request(url, headers={"Authorization": "token " + self.token, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return None
            fail(f"GET {path} returned HTTP {err.code}")

    def download(self, url: str) -> bytes:
        req = urllib.request.Request(url, headers={"Authorization": "token " + self.token})
        with urllib.request.urlopen(req, timeout=600) as resp:
            return resp.read()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    tag = os.environ.get("RELEASE_TAG", "")
    public = pathlib.Path(os.environ.get("RELEASE_PUBLIC_DIR", ""))
    notes_file = pathlib.Path(os.environ.get("RELEASE_NOTES_FILE", ""))
    token = os.environ.get("FORGEJO_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    server = os.environ.get("GITHUB_SERVER_URL", "https://forgejo.argentwolf.org")
    api_base = os.environ.get("FORGEJO_API_URL") or server.rstrip("/") + "/api/v1"
    repo = os.environ.get("GITHUB_REPOSITORY", "alan/activity-relay")

    if not tag.startswith("v"):
        fail(f"RELEASE_TAG must be a v* tag, got {tag!r}")
    if not token:
        fail("FORGEJO_TOKEN is not set")
    if not public.is_dir():
        fail(f"RELEASE_PUBLIC_DIR is not a directory: {public}")
    if not notes_file.is_file():
        fail(f"RELEASE_NOTES_FILE is missing: {notes_file}")

    version = tag[1:]
    prerelease = "-rc" in version
    body = notes_file.read_text(encoding="utf-8")

    files = sorted(p for p in public.iterdir() if p.is_file())
    names = {p.name for p in files}
    required = {"SHA256SUMS", "BUILD-METADATA.txt", "RELEASE-NOTES.md"}
    if not required <= names:
        fail(f"canonical public directory lacks {sorted(required - names)}")
    if not any(n.endswith(".deb") for n in names) or not any(n.endswith(".oci.tar") for n in names):
        fail("canonical public directory lacks the Debian package or OCI archive")

    # Verify the checksums before uploading anything.
    sums = {}
    for line in (public / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split(None, 1)
        sums[name.lstrip("*")] = digest
    for p in files:
        if p.name == "SHA256SUMS":
            continue
        if sums.get(p.name) != sha256(p.read_bytes()):
            fail(f"{p.name} does not match SHA256SUMS")

    api = Api(api_base, repo, token)

    if api.get_optional("/tags/" + urllib.parse.quote(tag, safe="")) is None:
        fail(f"tag {tag} does not exist on {repo}; refusing to create it")

    fields = {
        "tag_name": tag,
        "name": tag,
        "body": body,
        "draft": False,
        "prerelease": prerelease,
    }
    release = api.get_optional("/releases/tags/" + urllib.parse.quote(tag, safe=""))
    if release is None:
        _, release = api.request("POST", "/releases", fields)
        print(f"created release {tag} (id {release['id']})")
    else:
        _, release = api.request("PATCH", f"/releases/{release['id']}", fields)
        print(f"updated existing release {tag} (id {release['id']})")
    release_id = release["id"]

    _, assets = api.request("GET", f"/releases/{release_id}/assets")
    existing = {}
    for asset in assets or []:
        existing.setdefault(asset["name"], []).append(asset)

    for name, group in existing.items():
        if name not in names:
            for asset in group:
                api.request("DELETE", f"/releases/{release_id}/assets/{asset['id']}")
                print(f"removed unexpected asset {name}")

    for p in files:
        local = p.read_bytes()
        group = existing.get(p.name, [])
        keep = False
        if len(group) == 1:
            try:
                keep = sha256(api.download(group[0]["browser_download_url"])) == sha256(local)
            except Exception:
                keep = False
        if keep:
            print(f"unchanged asset {p.name}")
            continue
        for asset in group:
            api.request("DELETE", f"/releases/{release_id}/assets/{asset['id']}")
        boundary = uuid.uuid4().hex
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        payload = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="attachment"; filename="{p.name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n"
        ).encode() + local + f"\r\n--{boundary}--\r\n".encode()
        api.request(
            "POST",
            f"/releases/{release_id}/assets?name=" + urllib.parse.quote(p.name),
            payload,
            {"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        print(f"uploaded asset {p.name} ({len(local)} bytes)")

    _, final_assets = api.request("GET", f"/releases/{release_id}/assets")
    final_names = sorted(a["name"] for a in final_assets or [])
    if final_names != sorted(names):
        fail(f"release assets {final_names} do not match canonical assets {sorted(names)}")
    print(f"release_url={release.get('html_url', '')}")
    print("published assets: " + ", ".join(final_names))
    return 0


if __name__ == "__main__":
    sys.exit(main())
