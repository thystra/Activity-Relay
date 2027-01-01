#!/usr/bin/env python3
"""Tests for publishing released container images to GitHub Container Registry."""

import contextlib
import hashlib
import importlib.util
import io
import json
import pathlib
import re
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock

REPOSITORY = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW = REPOSITORY / ".github" / "workflows" / "ghcr-publish.yml"
SCRIPT = REPOSITORY / "scripts" / "release" / "publish-ghcr.py"
INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"

spec = importlib.util.spec_from_file_location("publish_ghcr", SCRIPT)
ghcr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ghcr)


def completed(data=b"", code=0):
    return subprocess.CompletedProcess([], code, stdout=data, stderr=b"")


def expression(value):
    return "$" + "{{ " + value + " }}"


class GHCRWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.script = SCRIPT.read_text(encoding="utf-8")

    def test_triggers_on_published_release_and_manual_tag(self):
        triggers = self.text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertIn("  release:\n    types: [published]\n", triggers)
        self.assertIn("  workflow_dispatch:\n", triggers)
        self.assertRegex(triggers, r"inputs:\n\s+tag:\n(?:\s+.*\n)*?\s+required: true\n\s+type: string")
        self.assertEqual(re.findall(r"^  ([a-z_]+):", triggers, re.M), ["release", "workflow_dispatch"])

    def test_only_runs_in_github_repository_with_limited_permissions(self):
        guard = "    if: " + expression("github.repository == 'thystra/Activity-Relay'") + "\n"
        self.assertIn(guard, self.text)
        self.assertIn("\npermissions:\n  contents: read\n  packages: write\n", self.text)
        self.assertEqual(set(re.findall(r"secrets\.([A-Za-z0-9_]+)", self.text)), {"GITHUB_TOKEN"})
        self.assertIn("persist-credentials: false", self.text)

    def test_downloads_and_verifies_before_publishing(self):
        self.assertLess(self.text.index("publish-ghcr.py download"), self.text.index("publish-ghcr.py publish"))
        self.assertIn('"release", "download"', self.script)
        body = self.script[self.script.index("def download("):self.script.index("def destination_tags(")]
        self.assertLess(body.index("verify_checksum("), body.index("inspect_archive("))

    def test_copies_released_archive_without_rebuilding(self):
        combined = self.text + self.script
        for forbidden in ("docker build", "docker push", "build-push-action", "docker/build", "podman build"):
            self.assertNotIn(forbidden, combined)
        self.assertIn('"copy", "--all", "--preserve-digests"', self.script)
        self.assertEqual(ghcr.IMAGE, "ghcr.io/thystra/activity-relay")

    def test_existing_github_release_workflow_remains_validation_only(self):
        legacy = (REPOSITORY / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", legacy)
        self.assertNotIn("\n  release:", legacy)
        self.assertNotIn("\n  push:", legacy)
        self.assertNotIn("packages: write", legacy)
        self.assertNotIn("publish-ghcr.py", legacy)


class GHCRPublishTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ghcr-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.work = self.root / "ghcr-publish"
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.tag = "v3.1.1"
        self.prerelease = False
        self.draft = False
        self.releases = ["v3.1.0", "v3.1.1"]
        self.registry = {}
        self.copies = []
        self.downloads = 0
        self.missing_polls = 0
        self.corrupt_push = False
        self.env = {
            "GITHUB_REPOSITORY": "thystra/Activity-Relay",
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "DISPATCH_TAG": self.tag,
            "GITHUB_TOKEN": "test-token",
            "GITHUB_ACTOR": "tester",
            "RUNNER_TEMP": str(self.root),
            "GHCR_ASSET_WAIT_SECONDS": "0",
            "GHCR_ASSET_POLL_SECONDS": "0",
        }
        self.make_archive()
        for patcher in (
            mock.patch.object(ghcr, "gh", side_effect=self.fake_gh),
            mock.patch.object(ghcr, "run", side_effect=self.fake_run),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_archive(self, tag=None, labels=None, architectures=("amd64", "arm64"), ref=None):
        self.tag = tag or self.tag
        version = self.tag[1:]
        files = {}

        def add(value, media):
            data = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True).encode()
            d = hashlib.sha256(data).hexdigest()
            files["blobs/sha256/" + d] = data
            return {"mediaType": media, "digest": "sha256:" + d, "size": len(data)}

        manifests = []
        for arch in architectures:
            config = add({"architecture": arch, "os": "linux",
                          "config": {"Labels": labels or {}}}, "application/vnd.oci.image.config.v1+json")
            layer = add(("layer-" + arch + version).encode(), "application/vnd.oci.image.layer.v1.tar+gzip")
            manifest = add({"schemaVersion": 2, "mediaType": MANIFEST,
                            "config": config, "layers": [layer]}, MANIFEST)
            manifest["platform"] = {"os": "linux", "architecture": arch}
            manifests.append(manifest)
        entry = add({"schemaVersion": 2, "mediaType": INDEX, "manifests": manifests}, INDEX)
        entry["annotations"] = {"org.opencontainers.image.ref.name": ref or version}
        self.index = files["blobs/sha256/" + entry["digest"].split(":", 1)[1]]
        files["index.json"] = json.dumps({"schemaVersion": 2, "mediaType": INDEX, "manifests": [entry]}).encode()
        files["oci-layout"] = b'{"imageLayoutVersion":"1.0.0"}'
        self.name = f"activity-relay_{version}_linux_amd64_arm64.oci.tar"
        with tarfile.open(self.assets / self.name, "w") as archive:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        data = (self.assets / self.name).read_bytes()
        (self.assets / "SHA256SUMS").write_text(
            f"{'0' * 64}  BUILD-METADATA.txt\n"
            f"{hashlib.sha256(data).hexdigest()}  {self.name}\n", encoding="utf-8",
        )
        self.env["DISPATCH_TAG"] = self.tag

    def fake_gh(self, env, args):
        if args[0] == "api" and "--paginate" in args:
            return "\n".join(self.releases) + "\n"
        if args[0] == "api":
            assets = []
            if self.missing_polls > 0:
                self.missing_polls -= 1
            else:
                assets = [{"name": n, "state": "uploaded"} for n in (self.name, "SHA256SUMS")]
            return json.dumps({
                "tag_name": self.tag, "draft": self.draft,
                "prerelease": self.prerelease, "assets": assets,
            })
        if args[:2] == ["release", "download"]:
            self.downloads += 1
            self.assertEqual(args[2], self.tag)
            self.assertIn("github.com/thystra/Activity-Relay", args)
            directory = pathlib.Path(args[args.index("--dir") + 1])
            patterns = [args[i + 1] for i, a in enumerate(args) if a == "--pattern"]
            self.assertEqual(sorted(patterns), sorted([self.name, "SHA256SUMS"]))
            for name in patterns:
                (directory / name).write_bytes((self.assets / name).read_bytes())
            return ""
        raise AssertionError(args)

    def fake_run(self, args, check=True, input=None, env=None):
        self.assertEqual(args[0], "skopeo")
        if args[1] == "login":
            self.assertEqual(input, b"test-token\n")
            authfile = pathlib.Path(args[args.index("--authfile") + 1])
            self.assertEqual(json.loads(authfile.read_text()), {"auths": {}})
            authfile.write_text("credential")
            return completed()
        if args[1] == "inspect":
            target = args[-1]
            if target.startswith("oci-archive:"):
                self.assertEqual(target, f"oci-archive:{self.work / self.name}:{self.tag[1:]}")
                return completed(self.index)
            self.assertTrue(target.startswith("docker://ghcr.io/thystra/activity-relay:"))
            tag = target.rsplit(":", 1)[1]
            if tag not in self.registry:
                if check:
                    raise ghcr.PublishError("manifest unknown")
                return completed(code=1)
            return completed(self.registry[tag])
        if args[1] == "copy":
            self.assertIn("--all", args)
            self.assertIn("--preserve-digests", args)
            self.assertEqual(args[-2], f"oci-archive:{self.work / self.name}:{self.tag[1:]}")
            target = args[-1]
            self.assertTrue(target.startswith("docker://ghcr.io/thystra/activity-relay:"))
            tag = target.rsplit(":", 1)[1]
            self.copies.append(tag)
            self.registry[tag] = b"different" if self.corrupt_push else self.index
            return completed()
        raise AssertionError(args)

    def execute(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                ghcr.download(self.env, self.work)
                ghcr.publish(self.env, self.work)
            finally:
                self.output = output.getvalue()

    def test_stable_release_publishes_version_minor_and_latest(self):
        self.execute()
        self.assertEqual(self.copies, ["3.1.1", "3.1", "latest"])
        self.assertEqual(set(self.registry.values()), {self.index})
        self.assertFalse((self.work / "auth.json").exists())

    def test_release_event_uses_published_release_tag(self):
        self.env.update({
            "GITHUB_EVENT_NAME": "release",
            "EVENT_RELEASE_TAG": "v3.1.1",
            "DISPATCH_TAG": "v9.9.9",
        })
        self.execute()
        self.assertEqual(self.copies, ["3.1.1", "3.1", "latest"])

    def test_prerelease_only_publishes_its_version(self):
        self.make_archive("v3.2.0-rc1")
        self.execute()
        self.assertEqual(self.copies, ["3.2.0-rc1"])

    def test_release_marked_prerelease_does_not_move_stable_tags(self):
        self.prerelease = True
        self.execute()
        self.assertEqual(self.copies, ["3.1.1"])

    def test_rerun_is_idempotent(self):
        self.execute()
        self.execute()
        self.assertEqual(self.copies, ["3.1.1", "3.1", "latest"])
        del self.registry["latest"]
        self.execute()
        self.assertEqual(self.copies, ["3.1.1", "3.1", "latest", "latest"])

    def test_older_release_does_not_move_newer_aliases(self):
        self.releases = ["v3.1.0", "v3.1.1", "v3.1.10", "v3.2.0", "v4.0.0-rc1"]
        self.execute()
        self.assertEqual(self.copies, ["3.1.1"])
        self.releases = ["v3.1.0", "v3.1.1", "v3.2.0"]
        self.execute()
        self.assertEqual(self.copies, ["3.1.1", "3.1"])

    def test_checksum_mismatch_prevents_publication(self):
        with open(self.assets / self.name, "ab") as f:
            f.write(b"changed")
        with self.assertRaisesRegex(ghcr.PublishError, "checksum mismatch"):
            self.execute()
        self.assertEqual(self.copies, [])
        self.assertFalse((self.work / "verified.json").exists())

    def test_missing_or_duplicate_checksum_is_rejected(self):
        sums = self.assets / "SHA256SUMS"
        original = sums.read_text()
        lines = original.splitlines(keepends=True)
        for content in (lines[0], original + lines[1]):
            with self.subTest(content=content):
                sums.write_text(content)
                with self.assertRaisesRegex(ghcr.PublishError, "exactly one checksum"):
                    self.execute()
        self.assertEqual(self.copies, [])

    def test_change_between_download_and_publish_is_rejected(self):
        with contextlib.redirect_stdout(io.StringIO()):
            ghcr.download(self.env, self.work)
            with open(self.work / self.name, "ab") as f:
                f.write(b"changed")
            with self.assertRaisesRegex(ghcr.PublishError, "checksum mismatch"):
                ghcr.publish(self.env, self.work)
        self.assertEqual(self.copies, [])

    def test_waits_for_assets_uploaded_after_release_creation(self):
        self.missing_polls = 2
        self.env["GHCR_ASSET_WAIT_SECONDS"] = "10"
        self.execute()
        self.assertEqual(self.downloads, 1)
        self.assertIn("waiting", self.output)
        self.assertEqual(self.copies, ["3.1.1", "3.1", "latest"])

    def test_missing_assets_time_out_without_publishing(self):
        self.missing_polls = 1
        with self.assertRaisesRegex(ghcr.PublishError, "timed out"):
            self.execute()
        self.assertEqual(self.copies, [])

    def test_draft_release_is_rejected(self):
        self.draft = True
        with self.assertRaisesRegex(ghcr.PublishError, "draft"):
            self.execute()
        self.assertEqual(self.downloads, 0)

    def test_invalid_tags_are_rejected(self):
        for tag in ("", "3.1.1", "latest", "v3.1", "v3.1.1;echo bad", "v3.1.1\n", "../v3.1.1"):
            with self.subTest(tag=tag):
                self.env["DISPATCH_TAG"] = tag
                with self.assertRaises(ghcr.PublishError):
                    self.execute()
        self.assertEqual(self.downloads, 0)

    def test_archive_for_another_version_is_rejected(self):
        self.make_archive(ref="3.1.0")
        with self.assertRaisesRegex(ghcr.PublishError, "archive reference"):
            self.execute()
        self.assertEqual(self.copies, [])

    def test_missing_platform_is_rejected(self):
        self.make_archive(architectures=("amd64",))
        with self.assertRaisesRegex(ghcr.PublishError, "missing platforms"):
            self.execute()
        self.assertEqual(self.copies, [])

    def test_published_digest_must_match_archive(self):
        self.corrupt_push = True
        with self.assertRaisesRegex(ghcr.PublishError, "expected"):
            self.execute()
        self.assertEqual(self.copies, ["3.1.1"])
        self.assertFalse((self.work / "auth.json").exists())

    def test_existing_different_version_is_not_overwritten(self):
        self.registry["3.1.1"] = b"older image"
        with self.assertRaisesRegex(ghcr.PublishError, "refusing to replace"):
            self.execute()
        self.assertEqual(self.copies, [])
        self.assertEqual(self.registry["3.1.1"], b"older image")
        self.assertFalse((self.work / "auth.json").exists())

    def test_missing_source_label_warns_and_labeled_image_does_not(self):
        self.execute()
        self.assertIn("::warning::", self.output)
        self.registry.clear()
        self.make_archive(labels={"org.opencontainers.image.source": ghcr.SOURCE})
        self.execute()
        self.assertNotIn("::warning::", self.output)

    def test_other_repository_cannot_run_script(self):
        env = dict(self.env, GITHUB_REPOSITORY="alan/Activity-Relay")
        with mock.patch.dict(ghcr.os.environ, env, clear=True), \
                mock.patch.object(ghcr.sys, "argv", ["publish-ghcr.py", "validate"]), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ghcr.main(), 1)


if __name__ == "__main__":
    unittest.main()
