#!/usr/bin/env python3
"""Tests for the tag-triggered Forgejo release workflow and its helper scripts."""
import hashlib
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

REPOSITORY = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW = REPOSITORY / ".forgejo" / "workflows" / "release.yml"
IDENTITY = REPOSITORY / "scripts" / "release" / "check-release-identity.sh"
NOTES = REPOSITORY / "scripts" / "release" / "release-notes.py"
PUBLISH = REPOSITORY / "scripts" / "release" / "publish-forgejo-release.py"


def git(cwd, *args):
    env = dict(os.environ)
    env.update({
        "GIT_AUTHOR_NAME": "Release Test",
        "GIT_AUTHOR_EMAIL": "release-test@example.invalid",
        "GIT_COMMITTER_NAME": "Release Test",
        "GIT_COMMITTER_EMAIL": "release-test@example.invalid",
    })
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        cwd=cwd, env=env, check=True, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )


class WorkflowTriggerTests(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_triggers_on_version_tag_push_and_keeps_manual_dispatch(self):
        self.assertIn('  push:\n    tags:\n      - "v*"\n', self.text)
        self.assertIn("  workflow_dispatch:\n", self.text)
        self.assertNotIn("expected_commit", self.text)
        self.assertNotIn("inputs.version", self.text)
        self.assertNotIn("BUILD ", self.text)

    def test_forgejo_workflow_has_no_permissions_block(self):
        self.assertNotIn("\npermissions:", "\n" + self.text)

    def test_validates_identity_before_building_and_publishes_last(self):
        identity = self.text.index("scripts/release/check-release-identity.sh")
        build = self.text.index("scripts/release/build-debian-artifacts.sh")
        tests = self.text.index("go test -count=1 -p 1 ./...")
        publish = self.text.index("scripts/release/publish-forgejo-release.py")
        self.assertLess(identity, tests)
        self.assertLess(tests, build)
        self.assertLess(build, publish)
        self.assertIn("FORGEJO_TOKEN: $" + "{{ github.token }}", self.text)
        self.assertIn("fetch-depth: 0", self.text)

    def test_github_mirror_release_workflow_stays_manual(self):
        mirror = (REPOSITORY / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertNotIn("\n  push:", mirror)
        self.assertIn("workflow_dispatch:", mirror)


class IdentityFixture:
    """A throw-away repository shaped like a prepared release commit."""

    def __init__(self, version="3.1.1", debian="3.1.1-1", image=None):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="release-identity-"))
        image = image or version
        git(self.dir, "init", "-q", "-b", "master")
        (self.dir / "debian").mkdir()
        (self.dir / "debian" / "changelog").write_text(
            f"activity-relay ({debian}) noble; urgency=medium\n\n"
            "  * Release.\n\n"
            " -- Release Test <release-test@example.invalid>  Thu, 31 Dec 2026 12:00:00 -0500\n",
            encoding="utf-8",
        )
        (self.dir / "CHANGELOG.md").write_text(
            f"# Changelog\n\n## [{version}] - 2026-12-31\n\n- Change.\n\n## [3.1.0] - 2026-10-06\n\n- Old.\n",
            encoding="utf-8",
        )
        (self.dir / "docs" / "releases").mkdir(parents=True)
        (self.dir / "docs" / "releases" / f"v{version}.md").write_text(
            f"# Activity-Relay v{version}\n\n- Application version: `{version}`\n"
            f"- Debian package version: `{debian}`\n",
            encoding="utf-8",
        )
        (self.dir / ".env.example").write_text(
            f"ACTIVITY_RELAY_IMAGE=ghcr.io/thystra/activity-relay:{image}\n", encoding="utf-8")
        (self.dir / "compose.yml").write_text(
            "services:\n  relay:\n"
            "    image: $" + "{ACTIVITY_RELAY_IMAGE:-ghcr.io/thystra/activity-relay:" + image + "}\n",
            encoding="utf-8",
        )
        git(self.dir, "add", "-A")
        git(self.dir, "commit", "-q", "-m", "prepare release")
        self.master = git(self.dir, "rev-parse", "HEAD").stdout.strip()
        git(self.dir, "update-ref", "refs/remotes/origin/master", self.master)

    def tag(self, name):
        git(self.dir, "tag", "-a", name, "-m", name)

    def run(self, ref, event="push", dispatch_tag=""):
        env = dict(os.environ)
        env.update({
            "RELEASE_EVENT_NAME": event,
            "RELEASE_REF": ref,
            "RELEASE_DISPATCH_TAG": dispatch_tag,
        })
        env.pop("GITHUB_OUTPUT", None)
        env.pop("GITHUB_ENV", None)
        return subprocess.run(
            ["bash", str(IDENTITY)], cwd=self.dir, env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class ReleaseIdentityTests(unittest.TestCase):
    def setUp(self):
        self.fixture = IdentityFixture()

    def tearDown(self):
        self.fixture.cleanup()

    def checkout_tag(self, name):
        git(self.fixture.dir, "checkout", "-q", "--detach", name)

    def test_accepts_matching_tag_on_master(self):
        self.fixture.tag("v3.1.1")
        self.checkout_tag("v3.1.1")
        result = self.fixture.run("refs/tags/v3.1.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("release_version=3.1.1", result.stdout)
        self.assertIn(f"release_commit={self.fixture.master}", result.stdout)

    def test_accepts_tag_on_older_master_commit(self):
        self.fixture.tag("v3.1.1")
        (self.fixture.dir / "later.txt").write_text("later\n", encoding="utf-8")
        git(self.fixture.dir, "add", "-A")
        git(self.fixture.dir, "commit", "-q", "-m", "later master commit")
        git(self.fixture.dir, "update-ref", "refs/remotes/origin/master", "HEAD")
        self.checkout_tag("v3.1.1")
        result = self.fixture.run("refs/tags/v3.1.1")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_tag_that_is_not_on_master(self):
        git(self.fixture.dir, "checkout", "-q", "-b", "side")
        (self.fixture.dir / "side.txt").write_text("side\n", encoding="utf-8")
        git(self.fixture.dir, "add", "-A")
        git(self.fixture.dir, "commit", "-q", "-m", "side commit")
        self.fixture.tag("v3.1.1")
        result = self.fixture.run("refs/tags/v3.1.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not on refs/remotes/origin/master", result.stderr)

    def test_rejects_tag_version_that_differs_from_repository(self):
        self.fixture.tag("v3.1.2")
        self.checkout_tag("v3.1.2")
        result = self.fixture.run("refs/tags/v3.1.2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match debian/changelog", result.stderr)

    def test_rejects_non_release_tag_and_branch_dispatch(self):
        self.fixture.tag("vendor")
        self.checkout_tag("vendor")
        result = self.fixture.run("refs/tags/vendor")
        self.assertNotEqual(result.returncode, 0)
        result = self.fixture.run("refs/heads/master", event="workflow_dispatch")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("release tag must be", result.stderr)

    def test_manual_dispatch_can_name_an_existing_tag(self):
        self.fixture.tag("v3.1.1")
        result = self.fixture.run("refs/heads/master", event="workflow_dispatch", dispatch_tag="v3.1.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("release_tag=v3.1.1", result.stdout)

    def test_rejects_missing_changelog_section(self):
        (self.fixture.dir / "CHANGELOG.md").write_text("# Changelog\n\n## [3.1.0] - 2026-10-06\n", encoding="utf-8")
        git(self.fixture.dir, "commit", "-q", "-am", "drop section")
        git(self.fixture.dir, "update-ref", "refs/remotes/origin/master", "HEAD")
        self.fixture.tag("v3.1.1")
        self.checkout_tag("v3.1.1")
        result = self.fixture.run("refs/tags/v3.1.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CHANGELOG.md has no ## [3.1.1] section", result.stderr)

    def test_rejects_release_notes_for_another_version(self):
        notes = self.fixture.dir / "docs" / "releases" / "v3.1.1.md"
        notes.write_text("# Activity-Relay v3.1.0\n", encoding="utf-8")
        git(self.fixture.dir, "commit", "-q", "-am", "wrong notes")
        git(self.fixture.dir, "update-ref", "refs/remotes/origin/master", "HEAD")
        self.fixture.tag("v3.1.1")
        self.checkout_tag("v3.1.1")
        result = self.fixture.run("refs/tags/v3.1.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not start with", result.stderr)


class ReleaseCandidateIdentityTests(unittest.TestCase):
    def test_release_candidate_matches_tilde_debian_version(self):
        fixture = IdentityFixture(version="3.2.0-rc1", debian="3.2.0~rc1-1", image="3.1.1")
        try:
            fixture.tag("v3.2.0-rc1")
            git(fixture.dir, "checkout", "-q", "--detach", "v3.2.0-rc1")
            result = fixture.run("refs/tags/v3.2.0-rc1")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("release_prerelease=true", result.stdout)
        finally:
            fixture.cleanup()


class ImageReferenceTests(unittest.TestCase):
    def test_rejects_stable_tag_when_compose_image_differs(self):
        fixture = IdentityFixture(version="3.1.1", image="3.1.0")
        try:
            fixture.tag("v3.1.1")
            git(fixture.dir, "checkout", "-q", "--detach", "v3.1.1")
            result = fixture.run("refs/tags/v3.1.1")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("ACTIVITY_RELAY_IMAGE", result.stderr)
        finally:
            fixture.cleanup()


class ReleaseNotesTests(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="release-notes-"))
        (self.dir / "CHANGELOG.md").write_text(
            "# Changelog\n\n## [Unreleased]\n\n- Pending.\n\n"
            "## [3.1.1] - 2026-12-31\n\n- Patch.\n\n"
            "## [3.1.0] - 2026-10-06\n\n- Stable.\n",
            encoding="utf-8",
        )

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_notes(self, version):
        return subprocess.run(
            ["python3", str(NOTES), version, str(self.dir / "out.md")],
            cwd=self.dir, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def test_prefers_versioned_release_notes(self):
        (self.dir / "docs" / "releases").mkdir(parents=True)
        (self.dir / "docs" / "releases" / "v3.1.1.md").write_text("# Activity-Relay v3.1.1\n", encoding="utf-8")
        result = self.run_notes("3.1.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.dir / "out.md").read_text(encoding="utf-8"), "# Activity-Relay v3.1.1\n")

    def test_falls_back_to_changelog_section(self):
        result = self.run_notes("3.1.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (self.dir / "out.md").read_text(encoding="utf-8"),
            "## [3.1.1] - 2026-12-31\n\n- Patch.\n",
        )

    def test_fails_without_any_notes(self):
        result = self.run_notes("3.1.2")
        self.assertNotEqual(result.returncode, 0)


class FakeForgejo(http.server.ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), FakeHandler)
        self.tags = {"v3.1.1"}
        self.releases = {}
        self.assets = {}
        self.next_id = 1
        self.calls = []


class FakeHandler(http.server.BaseHTTPRequestHandler):
    prefix = "/api/v1/repos/alan/activity-relay"

    def log_message(self, *args):
        pass

    def send_json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", "0")))

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        server = self.server
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/download/"):
            asset_id = int(path.rsplit("/", 1)[1])
            for assets in server.assets.values():
                for asset in assets:
                    if asset["id"] == asset_id:
                        data = asset["data"]
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
            self.send_json(404, {})
            return
        rest = path[len(self.prefix):] if path.startswith(self.prefix) else ""
        if rest.startswith("/tags/"):
            tag = urllib.parse.unquote(rest[len("/tags/"):])
            if tag in server.tags:
                self.send_json(200, {"name": tag})
            else:
                self.send_json(404, {"message": "not found"})
            return
        if rest.startswith("/releases/tags/"):
            tag = urllib.parse.unquote(rest[len("/releases/tags/"):])
            release = server.releases.get(tag)
            if release is None:
                self.send_json(404, {"message": "not found"})
            else:
                self.send_json(200, release)
            return
        if rest.startswith("/releases/") and rest.endswith("/assets"):
            release_id = int(rest.split("/")[2])
            assets = [
                {k: v for k, v in a.items() if k != "data"}
                for a in server.assets.get(release_id, [])
            ]
            self.send_json(200, assets)
            return
        self.send_json(404, {"message": "not found"})

    def do_POST(self):
        server = self.server
        parsed = urllib.parse.urlparse(self.path)
        rest = parsed.path[len(self.prefix):]
        server.calls.append(("POST", rest))
        if rest == "/releases":
            fields = json.loads(self.body())
            if fields["tag_name"] in server.releases:
                self.send_json(409, {"message": "exists"})
                return
            release = dict(fields)
            release["id"] = server.next_id
            server.next_id += 1
            release["html_url"] = f"{self.base}/release/{fields['tag_name']}"
            server.releases[fields["tag_name"]] = release
            server.assets[release["id"]] = []
            self.send_json(201, release)
            return
        if rest.endswith("/assets"):
            release_id = int(rest.split("/")[2])
            name = urllib.parse.parse_qs(parsed.query)["name"][0]
            raw = self.body()
            boundary = self.headers["Content-Type"].split("boundary=")[1].encode()
            part = raw.split(b"--" + boundary)[1]
            data = part.split(b"\r\n\r\n", 1)[1]
            if data.endswith(b"\r\n"):
                data = data[:-2]
            asset = {
                "id": server.next_id,
                "name": name,
                "data": data,
                "browser_download_url": f"{self.base}/download/{server.next_id}",
            }
            server.next_id += 1
            server.assets[release_id].append(asset)
            self.send_json(201, {k: v for k, v in asset.items() if k != "data"})
            return
        self.send_json(404, {})

    def do_PATCH(self):
        server = self.server
        rest = urllib.parse.urlparse(self.path).path[len(self.prefix):]
        server.calls.append(("PATCH", rest))
        release_id = int(rest.split("/")[2])
        fields = json.loads(self.body())
        for release in server.releases.values():
            if release["id"] == release_id:
                release.update(fields)
                self.send_json(200, release)
                return
        self.send_json(404, {})

    def do_DELETE(self):
        server = self.server
        rest = urllib.parse.urlparse(self.path).path[len(self.prefix):]
        server.calls.append(("DELETE", rest))
        parts = rest.split("/")
        release_id, asset_id = int(parts[2]), int(parts[4])
        server.assets[release_id] = [a for a in server.assets[release_id] if a["id"] != asset_id]
        self.send_response(204)
        self.end_headers()


class PublishReleaseTests(unittest.TestCase):
    def setUp(self):
        self.server = FakeForgejo()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="release-publish-"))
        self.public = self.dir / "public"
        self.public.mkdir()
        contents = {
            "activity-relay_3.1.1-1_amd64.deb": b"deb bytes",
            "activity-relay_3.1.1_amd64.cdx.json": b"{}",
            "activity-relay_3.1.1_linux_amd64_arm64.oci.tar": b"oci bytes",
            "BUILD-METADATA.txt": b"application_version=3.1.1\n",
            "RELEASE-NOTES.md": b"# Activity-Relay v3.1.1\n",
        }
        sums = []
        for name, data in contents.items():
            (self.public / name).write_bytes(data)
            sums.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
        (self.public / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")
        self.notes = self.dir / "notes.md"
        self.notes.write_text("# Activity-Relay v3.1.1\n\nNotes.\n", encoding="utf-8")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def publish(self, tag="v3.1.1"):
        env = dict(os.environ)
        env.update({
            "RELEASE_TAG": tag,
            "RELEASE_PUBLIC_DIR": str(self.public),
            "RELEASE_NOTES_FILE": str(self.notes),
            "FORGEJO_TOKEN": "test-token",
            "FORGEJO_API_URL": f"http://127.0.0.1:{self.server.server_port}/api/v1",
            "GITHUB_REPOSITORY": "alan/activity-relay",
        })
        return subprocess.run(
            ["python3", str(PUBLISH)], env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def asset_names(self):
        release = self.server.releases["v3.1.1"]
        return sorted(a["name"] for a in self.server.assets[release["id"]])

    def test_creates_release_with_canonical_assets(self):
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        release = self.server.releases["v3.1.1"]
        self.assertEqual(release["body"], self.notes.read_text(encoding="utf-8"))
        self.assertFalse(release["prerelease"])
        self.assertEqual(self.asset_names(), sorted(p.name for p in self.public.iterdir()))

    def test_rerun_is_idempotent(self):
        self.assertEqual(self.publish().returncode, 0)
        before = self.asset_names()
        self.server.calls.clear()
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(len(self.server.releases), 1)
        self.assertEqual(self.asset_names(), before)
        self.assertNotIn("POST", [c[0] for c in self.server.calls])
        self.assertIn("unchanged asset", result.stdout)

    def test_rerun_replaces_changed_and_unexpected_assets(self):
        self.assertEqual(self.publish().returncode, 0)
        release = self.server.releases["v3.1.1"]
        assets = self.server.assets[release["id"]]
        for asset in assets:
            if asset["name"] == "BUILD-METADATA.txt":
                asset["data"] = b"stale"
        assets.append({
            "id": 999, "name": "stray.txt", "data": b"stray",
            "browser_download_url": f"http://127.0.0.1:{self.server.server_port}/download/999",
        })
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertNotIn("stray.txt", self.asset_names())
        data = [a["data"] for a in self.server.assets[release["id"]] if a["name"] == "BUILD-METADATA.txt"]
        self.assertEqual(data, [b"application_version=3.1.1\n"])

    def test_refuses_to_publish_when_tag_is_missing(self):
        result = self.publish(tag="v3.1.2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not exist", result.stderr)
        self.assertEqual(self.server.releases, {})

    def test_refuses_assets_that_fail_checksums(self):
        (self.public / "BUILD-METADATA.txt").write_bytes(b"tampered")
        result = self.publish()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match SHA256SUMS", result.stderr)
        self.assertEqual(self.server.releases, {})


if __name__ == "__main__":
    unittest.main()
