#!/usr/bin/env python3
"""Tests for scripts/release/mirror-release-to-github.py using mock Forgejo and GitHub APIs."""
import contextlib
import hashlib
import importlib.util
import io
import http.server
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from unittest import mock

REPOSITORY = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPOSITORY / "scripts" / "release" / "mirror-release-to-github.py"
WORKFLOW = REPOSITORY / ".forgejo" / "workflows" / "release.yml"

FORGEJO_COMMIT = "a" * 40
OTHER_COMMIT = "b" * 40
TAG_OBJECT = "c" * 40


class State:
    def __init__(self):
        self.forgejo_release = None
        self.forgejo_assets = {}
        self.forgejo_tag_commit = FORGEJO_COMMIT
        self.github_tag = "annotated"  # annotated | lightweight | missing | mismatch
        self.github_tag_appears_after = 0
        self.github_tag_checks = 0
        self.github_releases = {}
        self.github_assets = {}
        self.next_id = 1
        self.calls = []
        self.github_requests = 0
        self.auth_log = []


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def parse_request(self):
        ok = super().parse_request()
        if ok:
            self.server.state.auth_log.append((self.path, self.headers.get("Authorization")))
        return ok

    def send_bytes(self, status, data, ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, payload):
        self.send_bytes(status, json.dumps(payload).encode())

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", "0")))

    @property
    def base(self):
        return f"http://localhost:{self.server.server_port}"

    def do_GET(self):
        st = self.server.state
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/forgejo/"):
            return self.forgejo_get(st, path)
        st.github_requests += 1
        return self.github_get(st, path)

    def forgejo_get(self, st, path):
        prefix = "/forgejo/api/v1/repos/alan/activity-relay"
        if path.startswith("/forgejo/download/"):
            name = urllib.parse.unquote(path[len("/forgejo/download/"):])
            if name in st.forgejo_assets:
                return self.send_bytes(200, st.forgejo_assets[name], "application/octet-stream")
            return self.send_json(404, {})
        rest = path[len(prefix):] if path.startswith(prefix) else ""
        if rest.startswith("/releases/tags/"):
            if st.forgejo_release is None:
                return self.send_json(404, {"message": "release not found"})
            return self.send_json(200, st.forgejo_release)
        if rest.startswith("/tags/"):
            return self.send_json(200, {"name": rest[6:], "commit": {"sha": st.forgejo_tag_commit}})
        return self.send_json(404, {})

    def github_get(self, st, path):
        prefix = "/github/repos/thystra/Activity-Relay"
        if path.startswith("/github/asset/"):
            asset_id = int(path.rsplit("/", 1)[1])
            for assets in st.github_assets.values():
                for asset in assets:
                    if asset["id"] == asset_id:
                        return self.send_bytes(200, asset["data"], "application/octet-stream")
            return self.send_json(404, {})
        rest = path[len(prefix):] if path.startswith(prefix) else ""
        if rest.startswith("/git/ref/tags/"):
            st.github_tag_checks += 1
            if st.github_tag == "missing" or st.github_tag_checks <= st.github_tag_appears_after:
                return self.send_json(404, {"message": "Not Found"})
            if st.github_tag == "lightweight":
                return self.send_json(200, {"object": {"type": "commit", "sha": FORGEJO_COMMIT}})
            sha = OTHER_COMMIT if st.github_tag == "mismatch" else FORGEJO_COMMIT
            return self.send_json(200, {"object": {"type": "tag", "sha": TAG_OBJECT}, "_commit": sha})
        if rest.startswith("/git/tags/"):
            sha = OTHER_COMMIT if st.github_tag == "mismatch" else FORGEJO_COMMIT
            return self.send_json(200, {"object": {"type": "commit", "sha": sha}})
        if rest.startswith("/releases/tags/"):
            tag = urllib.parse.unquote(rest[len("/releases/tags/"):])
            release = st.github_releases.get(tag)
            if release is None:
                return self.send_json(404, {"message": "Not Found"})
            return self.send_json(200, release)
        if rest.startswith("/releases/") and rest.endswith("/assets"):
            release_id = int(rest.split("/")[2])
            return self.send_json(200, [
                {k: v for k, v in a.items() if k != "data"} for a in st.github_assets.get(release_id, [])
            ])
        return self.send_json(404, {})

    def do_POST(self):
        st = self.server.state
        parsed = urllib.parse.urlparse(self.path)
        st.github_requests += 1
        rest = parsed.path[len("/github/repos/thystra/Activity-Relay"):]
        st.calls.append(("POST", rest))
        if rest == "/releases":
            fields = json.loads(self.body())
            if fields["tag_name"] in st.github_releases:
                return self.send_json(422, {"message": "already_exists"})
            release = dict(fields)
            release["id"] = st.next_id
            st.next_id += 1
            release["html_url"] = f"https://github.example/releases/{fields['tag_name']}"
            st.github_releases[fields["tag_name"]] = release
            st.github_assets[release["id"]] = []
            return self.send_json(201, release)
        if rest.endswith("/assets"):
            release_id = int(rest.split("/")[2])
            name = urllib.parse.parse_qs(parsed.query)["name"][0]
            data = self.body()
            asset_id = st.next_id
            st.next_id += 1
            st.github_assets[release_id].append({
                "id": asset_id,
                "name": name,
                "data": data,
                "url": f"{self.base}/github/asset/{asset_id}",
            })
            return self.send_json(201, {"id": asset_id, "name": name})
        if "/git/refs" in rest or rest.endswith("/git/tags"):
            return self.send_json(500, {"message": "tag creation is not allowed"})
        return self.send_json(404, {})

    def do_PATCH(self):
        st = self.server.state
        st.github_requests += 1
        rest = urllib.parse.urlparse(self.path).path[len("/github/repos/thystra/Activity-Relay"):]
        st.calls.append(("PATCH", rest))
        release_id = int(rest.split("/")[2])
        fields = json.loads(self.body())
        for release in st.github_releases.values():
            if release["id"] == release_id:
                release.update(fields)
                return self.send_json(200, release)
        return self.send_json(404, {})

    def do_DELETE(self):
        st = self.server.state
        st.github_requests += 1
        rest = urllib.parse.urlparse(self.path).path[len("/github/repos/thystra/Activity-Relay"):]
        st.calls.append(("DELETE", rest))
        parts = rest.split("/")
        asset_id = int(parts[3])
        for release_id, assets in st.github_assets.items():
            st.github_assets[release_id] = [a for a in assets if a["id"] != asset_id]
        self.send_response(204)
        self.end_headers()


class MirrorReleaseTests(unittest.TestCase):
    tag = "v3.1.1"

    def setUp(self):
        self.state = State()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.state = self.state
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="release-mirror-test-"))
        self.set_forgejo_release(self.tag)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def set_forgejo_release(self, tag, prerelease=False):
        version = tag[1:]
        base = f"http://127.0.0.1:{self.server.server_port}/forgejo/download/"
        contents = {
            f"activity-relay_{version}-1_amd64.deb": b"deb bytes",
            f"activity-relay_{version}_amd64.cdx.json": b"{}",
            f"activity-relay_{version}_linux_amd64_arm64.oci.tar": b"oci bytes",
            "BUILD-METADATA.txt": b"application_version=x\n",
            "RELEASE-NOTES.md": f"# Activity-Relay {tag}\n".encode(),
        }
        sums = "".join(f"{hashlib.sha256(d).hexdigest()}  {n}\n" for n, d in contents.items())
        contents["SHA256SUMS"] = sums.encode()
        self.state.forgejo_assets = contents
        self.state.forgejo_release = {
            "id": 84,
            "tag_name": tag,
            "name": tag,
            "body": f"# Activity-Relay {tag}\n\nNotes.\n",
            "draft": False,
            "prerelease": prerelease,
            "assets": [{"name": n, "browser_download_url": base + urllib.parse.quote(n)} for n in contents],
        }

    def run_mirror(self, token="mirror-token", tag=None, **extra):
        port = self.server.server_port
        env = dict(os.environ)
        for key in (
            "GH_RELEASE_MIRROR_TOKEN", "GITHUB_MIRROR_REPOSITORY",
            "GITHUB_MIRROR_API_URL", "GITHUB_MIRROR_UPLOAD_URL",
            "FORGEJO_SERVER_URL", "FORGEJO_API_URL", "FORGEJO_REPOSITORY",
            "FORGEJO_TOKEN",
        ):
            env.pop(key, None)
        env.update({
            "RELEASE_TAG": tag or self.tag,
            "GITHUB_MIRROR_REPOSITORY": "thystra/Activity-Relay",
            "FORGEJO_REPOSITORY": "alan/activity-relay",
            "FORGEJO_API_URL": f"http://127.0.0.1:{port}/forgejo/api/v1",
            "GITHUB_MIRROR_API_URL": f"http://localhost:{port}/github",
            "GITHUB_MIRROR_UPLOAD_URL": f"http://localhost:{port}/github",
            "MIRROR_TAG_WAIT_SECONDS": "2",
            "MIRROR_TAG_POLL_SECONDS": "0.2",
            "MIRROR_WORK_DIR": str(self.dir),
        })
        if token is not None:
            env["GH_RELEASE_MIRROR_TOKEN"] = token
        env.update(extra)
        return subprocess.run(
            ["python3", str(SCRIPT)], env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def github_asset_map(self, tag=None):
        release = self.state.github_releases[tag or self.tag]
        return {a["name"]: a["data"] for a in self.state.github_assets[release["id"]]}

    def test_creates_github_release_with_identical_assets_and_body(self):
        result = self.run_mirror()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        release = self.state.github_releases[self.tag]
        self.assertEqual(release["body"], self.state.forgejo_release["body"])
        self.assertFalse(release["prerelease"])
        self.assertNotIn("make_latest", release)
        self.assertEqual(self.github_asset_map(), self.state.forgejo_assets)
        self.assertNotIn("mirror-token", result.stdout + result.stderr)

    def test_waits_for_push_mirror_to_deliver_tag(self):
        self.state.github_tag_appears_after = 2
        result = self.run_mirror()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertGreaterEqual(self.state.github_tag_checks, 3)
        self.assertIn("waiting for the push mirror", result.stdout)

    def test_accepts_lightweight_github_tag(self):
        self.state.github_tag = "lightweight"
        result = self.run_mirror()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_fails_when_tag_never_reaches_github_without_creating_it(self):
        self.state.github_tag = "missing"
        result = self.run_mirror()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not appear on GitHub", result.stderr)
        self.assertEqual(self.state.github_releases, {})
        self.assertFalse(any("git/" in call[1] for call in self.state.calls))

    def test_fails_when_github_tag_points_to_another_commit(self):
        self.state.github_tag = "mismatch"
        result = self.run_mirror()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("resolves to", result.stderr)
        self.assertEqual(self.state.github_releases, {})

    def test_fails_when_forgejo_asset_does_not_match_checksums(self):
        self.state.forgejo_assets["BUILD-METADATA.txt"] = b"tampered"
        result = self.run_mirror()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match SHA256SUMS", result.stderr)
        self.assertEqual(self.state.github_requests, 0)

    def test_fails_when_forgejo_release_is_missing(self):
        self.state.forgejo_release = None
        result = self.run_mirror()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no release", result.stderr)

    def test_rerun_is_idempotent(self):
        self.assertEqual(self.run_mirror().returncode, 0)
        before = self.github_asset_map()
        self.state.calls.clear()
        result = self.run_mirror()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.state.github_releases), 1)
        self.assertEqual(self.github_asset_map(), before)
        self.assertEqual([c for c in self.state.calls if c[0] in ("POST", "DELETE")], [])
        self.assertIn("unchanged GitHub asset", result.stdout)

    def test_rerun_replaces_changed_and_removes_unexpected_assets(self):
        self.assertEqual(self.run_mirror().returncode, 0)
        release = self.state.github_releases[self.tag]
        assets = self.state.github_assets[release["id"]]
        for asset in assets:
            if asset["name"] == "BUILD-METADATA.txt":
                asset["data"] = b"stale"
        assets.append({
            "id": 999, "name": "stray.txt", "data": b"stray",
            "url": f"http://localhost:{self.server.server_port}/github/asset/999",
        })
        result = self.run_mirror()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.github_asset_map(), self.state.forgejo_assets)
        self.assertIn("removed unexpected GitHub asset stray.txt", result.stdout)

    def test_prerelease_sets_prerelease_and_make_latest_false(self):
        self.set_forgejo_release("v3.2.0-rc1", prerelease=True)
        result = self.run_mirror(tag="v3.2.0-rc1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        release = self.state.github_releases["v3.2.0-rc1"]
        self.assertTrue(release["prerelease"])
        self.assertEqual(release["make_latest"], "false")

    def test_missing_token_skips_without_contacting_github(self):
        for token in (None, ""):
            result = self.run_mirror(token=token)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("::warning::GH_RELEASE_MIRROR_TOKEN is not configured", result.stdout)
        self.assertEqual(self.state.github_requests, 0)
        self.assertEqual(self.state.github_releases, {})

    def load_script(self):
        spec = importlib.util.spec_from_file_location("mirror_release_to_github", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_runner_github_variables_do_not_change_github_target(self):
        module = self.load_script()
        port = self.server.server_port
        requests = []
        real_build_opener = urllib.request.build_opener

        class Recorder(urllib.request.BaseHandler):
            handler_order = 100

            def https_open(self, req):
                requests.append((req.get_method(), req.full_url, req.get_header("Authorization")))
                raise module.MirrorError("captured GitHub request")

        def build(*handlers):
            return real_build_opener(*handlers, Recorder())

        env = {
            "RELEASE_TAG": self.tag,
            "GH_RELEASE_MIRROR_TOKEN": "mirror-token",
            "FORGEJO_TOKEN": "forgejo-token",
            "GITHUB_MIRROR_REPOSITORY": "thystra/Activity-Relay",
            "FORGEJO_REPOSITORY": "alan/activity-relay",
            "FORGEJO_API_URL": f"http://127.0.0.1:{port}/forgejo/api/v1",
            "GITHUB_SERVER_URL": "https://forgejo.argentwolf.org",
            "GITHUB_API_URL": "https://forgejo.argentwolf.org/api/v1",
            "GITHUB_UPLOAD_URL": "https://forgejo.argentwolf.org/api/uploads",
            "GITHUB_REPOSITORY": "alan/activity-relay",
            "MIRROR_TAG_WAIT_SECONDS": "0",
            "MIRROR_WORK_DIR": str(self.dir),
            "no_proxy": "*",
        }
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(module.urllib.request, "build_opener", side_effect=build), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            result = module.main()
        self.assertEqual(result, 1, out.getvalue())
        self.assertEqual(requests, [(
            "GET",
            "https://api.github.com/repos/thystra/Activity-Relay/git/ref/tags/v3.1.1",
            "Bearer mirror-token",
        )])
        for path, auth in self.state.auth_log:
            self.assertTrue(path.startswith("/forgejo/"), path)
            self.assertEqual(auth, "token forgejo-token")

        defaults = module.GitHub(
            module.DEFAULT_GITHUB_API_URL, module.DEFAULT_GITHUB_UPLOAD_URL,
            "thystra/Activity-Relay", "mirror-token",
        )
        self.assertEqual(defaults.upload, "https://uploads.github.com")
        self.assertEqual(
            {origin[1] for origin in defaults.http.allowed_origins},
            {"api.github.com", "uploads.github.com"},
        )

    def test_same_host_guard_refuses_before_sending_credentials(self):
        port = self.server.server_port
        forgejo = f"http://127.0.0.1:{port}"
        cases = [
            {"GITHUB_MIRROR_API_URL": forgejo + "/github"},
            {"GITHUB_MIRROR_UPLOAD_URL": forgejo + "/github"},
            {"GITHUB_MIRROR_API_URL": "https://127.0.0.1:444/api/v1"},
            {
                "FORGEJO_SERVER_URL": forgejo,
                "GITHUB_MIRROR_API_URL": forgejo + "/github",
            },
        ]
        for case in cases:
            with self.subTest(case=case):
                self.state.auth_log.clear()
                result = self.run_mirror(FORGEJO_TOKEN="forgejo-token", **case)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("same as the Forgejo host", result.stderr)
                self.assertEqual(self.state.auth_log, [])
                self.assertNotIn("mirror-token", result.stdout + result.stderr)

    def test_forgejo_target_cannot_be_github(self):
        result = self.run_mirror(FORGEJO_TOKEN="forgejo-token", FORGEJO_API_URL="https://api.github.com")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Forgejo host is a GitHub host", result.stderr)
        self.assertEqual(self.state.auth_log, [])

    def test_forgejo_variables_are_required_instead_of_runner_fallbacks(self):
        result = self.run_mirror(
            FORGEJO_REPOSITORY="",
            GITHUB_REPOSITORY="alan/activity-relay",
            GITHUB_SERVER_URL="https://github.com",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FORGEJO_REPOSITORY must be owner/repo", result.stderr)
        self.assertEqual(self.state.auth_log, [])

    def test_each_token_is_sent_only_to_its_own_service(self):
        result = self.run_mirror(FORGEJO_TOKEN="forgejo-token")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.state.auth_log)
        for path, auth in self.state.auth_log:
            if path.startswith("/forgejo/"):
                self.assertEqual(auth, "token forgejo-token", path)
            else:
                self.assertEqual(auth, "Bearer mirror-token", path)

    def test_asset_url_on_another_host_is_refused(self):
        port = self.server.server_port
        self.state.forgejo_release["assets"][0]["browser_download_url"] = (
            f"http://localhost:{port}/github/elsewhere"
        )
        result = self.run_mirror(FORGEJO_TOKEN="forgejo-token")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing to send credentials", result.stderr)
        self.assertEqual(self.state.github_requests, 0)

    def test_redirect_to_another_host_drops_authorization(self):
        module = self.load_script()
        port = self.server.server_port
        handler = module.RedirectWithoutForeignCredentials(
            {module.url_origin(f"http://localhost:{port}")}
        )
        req = urllib.request.Request(
            f"http://localhost:{port}/github/asset/1",
            headers={"Authorization": "Bearer mirror-token"},
        )
        same = handler.redirect_request(req, None, 302, "Found", {}, f"http://localhost:{port}/other")
        self.assertEqual(same.get_header("Authorization"), "Bearer mirror-token")
        foreign = handler.redirect_request(
            req, None, 302, "Found", {}, "https://objects.example.invalid/asset"
        )
        self.assertIsNone(foreign.get_header("Authorization"))

    def test_rejects_invalid_tag(self):
        result = self.run_mirror(tag="master")
        self.assertNotEqual(result.returncode, 0)


class MirrorWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_mirror_runs_after_forgejo_publication_with_secret(self):
        publish = self.text.index("scripts/release/publish-forgejo-release.py")
        mirror = self.text.index("scripts/release/mirror-release-to-github.py")
        self.assertLess(publish, mirror)
        self.assertIn("GH_RELEASE_MIRROR_TOKEN: $" + "{{ secrets.GH_RELEASE_MIRROR_TOKEN }}", self.text)
        self.assertNotIn("\npermissions:", "\n" + self.text)

    def test_mirror_only_dispatch_input_exists(self):
        self.assertIn("      mirror_only:\n", self.text)
        self.assertIn("Mirror existing Forgejo release to GitHub (mirror only)", self.text)
        self.assertIn("inputs.mirror_only", self.text)

    def test_workflow_sets_explicit_mirror_and_forgejo_addresses(self):
        mirror_steps = self.text[self.text.index("      - name: Mirror Forgejo release to GitHub"):]
        self.assertEqual(mirror_steps.count("GITHUB_MIRROR_API_URL: https://api.github.com"), 2)
        self.assertEqual(mirror_steps.count("GITHUB_MIRROR_UPLOAD_URL: https://uploads.github.com"), 2)
        self.assertEqual(mirror_steps.count("FORGEJO_API_URL:"), 2)
        for name in ("GITHUB_API_URL", "GITHUB_UPLOAD_URL", "GITHUB_SERVER_URL"):
            self.assertNotIn("          " + name + ":", self.text)

    def test_only_ghcr_workflow_reacts_to_releases(self):
        for path in (REPOSITORY / ".github" / "workflows").glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            if path.name == "ghcr-publish.yml":
                # This workflow only copies checksum-verified released images.
                self.assertIn('  release:\n    types: [published]\n', text)
                self.assertNotIn("  push:", text.split("jobs:", 1)[0], path.name)
            else:
                self.assertNotIn("release:", text.split("jobs:", 1)[0], path.name)


if __name__ == "__main__":
    unittest.main()
