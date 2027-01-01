#!/usr/bin/env python3
"""Copy a published Forgejo release to the GitHub mirror of the same repository.

Usage: mirror-release-to-github.py

Forgejo stays the release authority. This script only copies an already
published Forgejo release to GitHub: the same release body, the same
prerelease flag, and the same asset bytes, verified against the release's
SHA256SUMS. It never creates a tag on GitHub. It waits for the push mirror to
deliver the tag, checks that the GitHub tag resolves to the same commit as the
Forgejo tag, and only then creates or updates the GitHub release for that tag.

The script uses only the Python standard library and is configured entirely by
environment variables, so it can be copied to other mirrored repositories.

Environment:
  RELEASE_TAG                 tag to mirror, for example v3.1.1 (required)
  GH_RELEASE_MIRROR_TOKEN     GitHub token with Contents: read and write on the
                              GitHub repository. When empty, the script prints a
                              warning and exits 0 without contacting GitHub.
  GITHUB_MIRROR_REPOSITORY    GitHub owner/repo (required when the token is set)
  FORGEJO_REPOSITORY          Forgejo owner/repo (required when the token is set)
  FORGEJO_SERVER_URL          Forgejo base URL
                              (default: https://forgejo.argentwolf.org)
  FORGEJO_API_URL             full Forgejo API base, overrides FORGEJO_SERVER_URL
  FORGEJO_TOKEN               optional Forgejo token; needed for private repos
  GITHUB_MIRROR_API_URL       GitHub API base (default https://api.github.com)
  GITHUB_MIRROR_UPLOAD_URL    GitHub upload base (default https://uploads.github.com)
  MIRROR_TAG_WAIT_SECONDS     how long to wait for the tag on GitHub (default 900)
  MIRROR_TAG_POLL_SECONDS     delay between tag checks (default 20)
  MIRROR_WORK_DIR             directory for downloaded assets (default: a
                              temporary directory that is removed afterwards)

The Forgejo runner also defines GitHub-compatible variables such as
GITHUB_API_URL and GITHUB_SERVER_URL, pointing at the Forgejo instance. This
script ignores all of those runner variables. Each token is sent only to the
hosts configured for that service, and the script fails before any request if
the GitHub and Forgejo hosts are the same.

Exit status: 0 when mirrored or skipped because no token is configured;
non-zero when a configured mirror fails.
"""
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

TAG_PATTERN = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+(-rc[1-9][0-9]*)?$")
USER_AGENT = "forgejo-release-mirror"
DEFAULT_GITHUB_API_URL = "https://api.github.com"
DEFAULT_GITHUB_UPLOAD_URL = "https://uploads.github.com"
PUBLIC_GITHUB_HOSTS = {"github.com", "api.github.com", "uploads.github.com"}


class MirrorError(Exception):
    pass


def log(message: str) -> None:
    print(message, flush=True)


def warn(message: str) -> None:
    print(f"::warning::{message}", flush=True)


def strip_query(url: str) -> str:
    return url.split("?", 1)[0]


def url_host(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url)
        parsed.port  # validate the port
    except ValueError:
        raise MirrorError(f"invalid URL: {strip_query(url)!r}") from None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise MirrorError(f"invalid HTTP URL: {strip_query(url)!r}")
    if parsed.username is not None or parsed.password is not None:
        raise MirrorError("URLs containing credentials are not allowed")
    return parsed.hostname.rstrip(".").lower()


def url_origin(url: str):
    host = url_host(url)
    parsed = urllib.parse.urlsplit(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return parsed.scheme, host, port


class RedirectWithoutForeignCredentials(urllib.request.HTTPRedirectHandler):
    """Follow asset redirects, keeping Authorization only on allowed origins."""

    def __init__(self, allowed_origins) -> None:
        super().__init__()
        self.allowed_origins = allowed_origins

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            try:
                allowed = url_origin(newurl) in self.allowed_origins
            except MirrorError:
                allowed = False
            if not allowed:
                for name in list(redirected.headers):
                    if name.lower() == "authorization":
                        del redirected.headers[name]
        return redirected


class Http:
    """Minimal JSON/binary HTTP client that never prints credentials."""

    def __init__(self, token: str = "", auth_scheme: str = "token", allowed_urls=()) -> None:
        self.token = token
        self.auth_scheme = auth_scheme
        self.allowed_origins = {url_origin(url) for url in allowed_urls}
        self.opener = urllib.request.build_opener(
            RedirectWithoutForeignCredentials(self.allowed_origins)
        )

    def request(self, method, url, body=None, headers=None, accept="application/json"):
        hdrs = {"Accept": accept, "User-Agent": USER_AGENT}
        if self.token:
            if url_origin(url) not in self.allowed_origins:
                raise MirrorError(
                    f"refusing to send credentials to {strip_query(url)}: "
                    "the URL is not one of the configured service addresses"
                )
            hdrs["Authorization"] = f"{self.auth_scheme} {self.token}"
        else:
            url_host(url)
        data = None
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        elif body is not None:
            data = body
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with self.opener.open(req, timeout=900) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.read()
        except urllib.error.URLError as err:
            raise MirrorError(f"{method} {strip_query(url)} failed: {err.reason}") from None

    def json(self, method, url, body=None, ok=(200, 201), missing_ok=False):
        status, payload = self.request(method, url, body)
        if missing_ok and status == 404:
            return None
        if status not in ok:
            raise MirrorError(f"{method} {strip_query(url)} returned HTTP {status}: {error_detail(payload)}")
        return json.loads(payload) if payload else None

    def delete(self, url):
        status, payload = self.request("DELETE", url)
        if status not in (200, 204, 404):
            raise MirrorError(f"DELETE {strip_query(url)} returned HTTP {status}: {error_detail(payload)}")

    def download(self, url, accept="application/octet-stream"):
        status, payload = self.request("GET", url, accept=accept)
        if status != 200:
            raise MirrorError(f"GET {strip_query(url)} returned HTTP {status}: {error_detail(payload)}")
        return payload


def error_detail(payload: bytes) -> str:
    try:
        return str(json.loads(payload).get("message", ""))[:200]
    except Exception:
        return payload[:200].decode(errors="replace")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def quote(value: str) -> str:
    return urllib.parse.quote(value, safe="")


class Forgejo:
    def __init__(self, api: str, repo: str, token: str) -> None:
        self.api = api.rstrip("/")
        self.repo = repo
        self.http = Http(token, "token", allowed_urls=(self.api,))

    def url(self, path: str) -> str:
        return f"{self.api}/repos/{self.repo}{path}"

    def tag_commit(self, tag: str) -> str:
        info = self.http.json("GET", self.url("/tags/" + quote(tag)), missing_ok=True)
        if info is None:
            raise MirrorError(f"tag {tag} does not exist on Forgejo")
        return info["commit"]["sha"]

    def release(self, tag: str):
        release = self.http.json("GET", self.url("/releases/tags/" + quote(tag)), missing_ok=True)
        if release is None:
            raise MirrorError(f"Forgejo has no release for {tag}")
        if release.get("draft"):
            raise MirrorError(f"the Forgejo release for {tag} is still a draft")
        return release

    def download_asset(self, asset) -> bytes:
        return self.http.download(asset["browser_download_url"])


class GitHub:
    def __init__(self, api: str, upload: str, repo: str, token: str) -> None:
        self.api = api.rstrip("/")
        self.upload = upload.rstrip("/")
        self.repo = repo
        self.http = Http(token, "Bearer", allowed_urls=(self.api, self.upload))

    def url(self, path: str) -> str:
        return f"{self.api}/repos/{self.repo}{path}"

    def tag_commit(self, tag: str):
        """Return the commit a tag resolves to, or None when the tag is absent."""
        ref = self.http.json("GET", self.url("/git/ref/tags/" + quote(tag)), missing_ok=True)
        if ref is None:
            return None
        obj = ref["object"]
        for _ in range(5):
            if obj["type"] == "commit":
                return obj["sha"]
            if obj["type"] != "tag":
                raise MirrorError(f"GitHub tag {tag} points to a {obj['type']}, not a commit")
            obj = self.http.json("GET", self.url("/git/tags/" + obj["sha"]))["object"]
        raise MirrorError(f"GitHub tag {tag} has too many nested tag objects")

    def release(self, tag: str):
        return self.http.json("GET", self.url("/releases/tags/" + quote(tag)), missing_ok=True)

    def assets(self, release_id: int):
        assets = []
        page = 1
        while True:
            batch = self.http.json("GET", self.url(f"/releases/{release_id}/assets?per_page=100&page={page}"))
            assets.extend(batch or [])
            if not batch or len(batch) < 100:
                return assets
            page += 1

    def download_asset(self, asset) -> bytes:
        return self.http.download(asset["url"])


def parse_sums(text: str) -> dict:
    sums = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            raise MirrorError(f"invalid SHA256SUMS line: {line!r}")
        sums[parts[1].lstrip("*")] = parts[0]
    return sums


def fetch_forgejo_assets(forgejo: Forgejo, release, work: pathlib.Path) -> dict:
    """Download every Forgejo release asset and verify it against SHA256SUMS."""
    files = {}
    for asset in release.get("assets") or []:
        name = asset["name"]
        if "/" in name or name in ("", ".", ".."):
            raise MirrorError(f"unexpected asset name on the Forgejo release: {name!r}")
        data = forgejo.download_asset(asset)
        (work / name).write_bytes(data)
        files[name] = data
    if "SHA256SUMS" not in files:
        raise MirrorError("the Forgejo release has no SHA256SUMS asset")
    sums = parse_sums(files["SHA256SUMS"].decode("utf-8"))
    expected = set(sums) | {"SHA256SUMS"}
    if set(files) != expected:
        raise MirrorError(
            "Forgejo release assets do not match SHA256SUMS: "
            f"assets {sorted(files)}, checksums list {sorted(expected)}"
        )
    for name, digest in sums.items():
        if sha256(files[name]) != digest:
            raise MirrorError(f"Forgejo asset {name} does not match SHA256SUMS")
    log(f"verified {len(files)} Forgejo release assets against SHA256SUMS")
    return files


def wait_for_github_tag(github: GitHub, tag: str, expected_commit: str, wait: float, poll: float) -> None:
    deadline = time.monotonic() + wait
    announced = False
    while True:
        commit = github.tag_commit(tag)
        if commit is not None:
            if commit != expected_commit:
                raise MirrorError(
                    f"GitHub tag {tag} resolves to {commit}, but the Forgejo tag resolves to {expected_commit}"
                )
            log(f"GitHub tag {tag} resolves to {commit}, matching Forgejo")
            return
        if time.monotonic() >= deadline:
            raise MirrorError(
                f"tag {tag} did not appear on GitHub within {int(wait)} seconds; "
                "check the Forgejo push mirror, then re-run the mirror"
            )
        if not announced:
            log(f"waiting for the push mirror to deliver {tag} to GitHub (up to {int(wait)} seconds)")
            announced = True
        time.sleep(poll)


def sync_github_release(github: GitHub, tag: str, source, files: dict, prerelease: bool) -> None:
    fields = {
        "tag_name": tag,
        "name": source.get("name") or tag,
        "body": source.get("body") or "",
        "draft": False,
        "prerelease": prerelease,
    }
    if prerelease:
        fields["make_latest"] = "false"

    release = github.release(tag)
    if release is None:
        release = github.json_create(fields)
        log(f"created GitHub release {tag} (id {release['id']})")
    else:
        release = github.http.json("PATCH", github.url(f"/releases/{release['id']}"), fields)
        log(f"updated existing GitHub release {tag} (id {release['id']})")
    release_id = release["id"]

    existing = {}
    for asset in github.assets(release_id):
        existing.setdefault(asset["name"], []).append(asset)

    for name, group in existing.items():
        if name not in files:
            for asset in group:
                github.http.delete(github.url(f"/releases/assets/{asset['id']}"))
                log(f"removed unexpected GitHub asset {name}")

    for name in sorted(files):
        data = files[name]
        group = existing.get(name, [])
        keep = False
        if len(group) == 1:
            try:
                keep = sha256(github.download_asset(group[0])) == sha256(data)
            except MirrorError:
                keep = False
        if keep:
            log(f"unchanged GitHub asset {name}")
            continue
        for asset in group:
            github.http.delete(github.url(f"/releases/assets/{asset['id']}"))
        url = github.upload + github_upload_path(github.repo, release_id, name)
        status, payload = github.http.request(
            "POST", url, data, {"Content-Type": "application/octet-stream"}
        )
        if status not in (200, 201):
            raise MirrorError(f"uploading {name} returned HTTP {status}: {error_detail(payload)}")
        log(f"uploaded GitHub asset {name} ({len(data)} bytes)")

    final = github.assets(release_id)
    final_names = sorted(a["name"] for a in final)
    if final_names != sorted(files):
        raise MirrorError(f"GitHub release assets {final_names} do not match Forgejo assets {sorted(files)}")
    for asset in final:
        if sha256(github.download_asset(asset)) != sha256(files[asset["name"]]):
            raise MirrorError(f"GitHub asset {asset['name']} differs from the Forgejo asset after upload")
    final_release = github.release(tag)
    if final_release is None or (final_release.get("body") or "") != fields["body"]:
        raise MirrorError("GitHub release body differs from the Forgejo release body after update")
    if bool(final_release.get("prerelease")) != prerelease or final_release.get("draft"):
        raise MirrorError("GitHub release prerelease or draft flag is wrong after update")
    log(f"github_release_url={final_release.get('html_url', '')}")
    log("mirrored assets: " + ", ".join(final_names))


def github_upload_path(repo: str, release_id: int, name: str) -> str:
    return f"/repos/{repo}/releases/{release_id}/assets?name=" + quote(name)


def _create(self: GitHub, fields):
    return self.http.json("POST", self.url("/releases"), fields, ok=(200, 201))


GitHub.json_create = _create


def env_float(name: str, default: float) -> float:
    value = os.environ.get(name, "")
    if value == "":
        return default
    try:
        result = float(value)
    except ValueError:
        raise MirrorError(f"{name} must be a number, got {value!r}") from None
    if result < 0:
        raise MirrorError(f"{name} must not be negative")
    return result


def main() -> int:
    try:
        tag = os.environ.get("RELEASE_TAG", "").strip()
        if not TAG_PATTERN.match(tag):
            raise MirrorError(f"RELEASE_TAG must be vX.Y.Z or vX.Y.Z-rcN, got {tag!r}")

        token = os.environ.get("GH_RELEASE_MIRROR_TOKEN", "").strip()
        if not token:
            warn(
                "GH_RELEASE_MIRROR_TOKEN is not configured; skipping the GitHub release mirror "
                f"for {tag}. The Forgejo release is unaffected."
            )
            return 0

        github_repo = os.environ.get("GITHUB_MIRROR_REPOSITORY", "").strip()
        if not re.fullmatch(r"[^/\s]+/[^/\s]+", github_repo):
            raise MirrorError("GITHUB_MIRROR_REPOSITORY must be owner/repo")
        forgejo_repo = os.environ.get("FORGEJO_REPOSITORY", "").strip()
        if not re.fullmatch(r"[^/\s]+/[^/\s]+", forgejo_repo):
            raise MirrorError("FORGEJO_REPOSITORY must be owner/repo")
        server = os.environ.get("FORGEJO_SERVER_URL", "").strip() or "https://forgejo.argentwolf.org"
        forgejo_api = os.environ.get("FORGEJO_API_URL", "").strip() or server.rstrip("/") + "/api/v1"

        # Never read the runner's GITHUB_API_URL, GITHUB_UPLOAD_URL or other
        # generic GITHUB_* variables here: the Forgejo runner points them at
        # the Forgejo instance.
        github_api = os.environ.get("GITHUB_MIRROR_API_URL", "").strip() or DEFAULT_GITHUB_API_URL
        github_upload = os.environ.get("GITHUB_MIRROR_UPLOAD_URL", "").strip() or DEFAULT_GITHUB_UPLOAD_URL

        forgejo_hosts = {url_host(forgejo_api)}
        if os.environ.get("FORGEJO_SERVER_URL", "").strip() or not os.environ.get("FORGEJO_API_URL", "").strip():
            forgejo_hosts.add(url_host(server))
        github_hosts = {url_host(github_api), url_host(github_upload)}
        overlap = forgejo_hosts & github_hosts
        if overlap:
            raise MirrorError(
                "refusing to mirror: the GitHub target host is the same as the Forgejo host ("
                + ", ".join(sorted(overlap)) + "); check GITHUB_MIRROR_API_URL, "
                "GITHUB_MIRROR_UPLOAD_URL, FORGEJO_SERVER_URL and FORGEJO_API_URL"
            )
        wrong_forgejo = forgejo_hosts & PUBLIC_GITHUB_HOSTS
        if wrong_forgejo:
            raise MirrorError(
                "refusing to mirror: the Forgejo host is a GitHub host ("
                + ", ".join(sorted(wrong_forgejo)) + "); check FORGEJO_SERVER_URL and FORGEJO_API_URL"
            )

        wait = env_float("MIRROR_TAG_WAIT_SECONDS", 900)
        poll = env_float("MIRROR_TAG_POLL_SECONDS", 20)

        forgejo = Forgejo(forgejo_api, forgejo_repo, os.environ.get("FORGEJO_TOKEN", ""))
        github = GitHub(github_api, github_upload, github_repo, token)

        source = forgejo.release(tag)
        commit = forgejo.tag_commit(tag)
        log(f"Forgejo release {tag} is published from commit {commit}")
        prerelease = "-rc" in tag[1:]
        if bool(source.get("prerelease")) != prerelease:
            warn(f"Forgejo release {tag} prerelease={source.get('prerelease')}; using {prerelease} from the tag")

        work_env = os.environ.get("MIRROR_WORK_DIR", "")
        work = pathlib.Path(work_env) if work_env else pathlib.Path(tempfile.mkdtemp(prefix="release-mirror-"))
        work.mkdir(parents=True, exist_ok=True)
        try:
            files = fetch_forgejo_assets(forgejo, source, work)
            wait_for_github_tag(github, tag, commit, wait, poll)
            sync_github_release(github, tag, source, files, prerelease)
        finally:
            if not work_env:
                shutil.rmtree(work, ignore_errors=True)
        return 0
    except MirrorError as err:
        print(f"::error::GitHub release mirror failed: {err}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
