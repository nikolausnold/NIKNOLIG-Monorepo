import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/android-release.yml"


@unittest.skipUnless(
    all(shutil.which(tool) for tool in ("bash", "keytool", "jar", "jarsigner")),
    "JDK and bash are required for bundle signature regression tests",
)
class StoreBundleSignatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace = tempfile.TemporaryDirectory(prefix="niknolig-store-test-")
        cls.addClassCleanup(cls.workspace.cleanup)
        cls.root = Path(cls.workspace.name)
        cls.environment = dict(os.environ, STORE_TEST_PASSWORD="local-test-only")
        cls.alias = "upload-test"
        for name in ("trusted", "other"):
            cls.run_jdk(
                "keytool", "-genkeypair", "-alias", cls.alias,
                "-keyalg", "RSA", "-keysize", "2048", "-validity", "3650",
                "-dname", "CN=LocalBundleTest", "-storetype", "PKCS12",
                "-keystore", str(cls.root / f"{name}.p12"),
                "-storepass:env", "STORE_TEST_PASSWORD",
            )
        (cls.root / "payload.txt").write_text("Bundle signature fixture\n")
        cls.unsigned = cls.root / "unsigned.aab"
        cls.run_jdk(
            "jar", "--create", "--file", str(cls.unsigned),
            "-C", str(cls.root), "payload.txt",
        )
        cls.signed = cls.root / "signed.aab"
        shutil.copyfile(cls.unsigned, cls.signed)
        cls.run_jdk(
            "jarsigner", "-keystore", str(cls.root / "trusted.p12"),
            "-storetype", "PKCS12", "-storepass:env", "STORE_TEST_PASSWORD",
            str(cls.signed), cls.alias,
        )
        match = re.search(
            r"^          verify_bundle\(\) \{.*?^          \}",
            WORKFLOW.read_text(), re.MULTILINE | re.DOTALL,
        )
        if match is None:
            raise AssertionError("Workflow bundle verifier is missing")
        cls.verifier = textwrap.dedent(match.group())

    @classmethod
    def run_jdk(cls, *command):
        subprocess.run(
            command, env=cls.environment, check=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(self.directory.cleanup)
        self.cwd = Path(self.directory.name)

    def prepare_bundle(self, source, module="niknolig"):
        output = self.cwd / "apps" / module / "build/outputs/bundle/release"
        output.mkdir(parents=True)
        bundle = output / "app-release.aab"
        shutil.copyfile(source, bundle)
        return bundle

    def verify(self, module="niknolig", store="trusted"):
        return subprocess.run(
            ["bash", "-c", 'set -euo pipefail\n' + self.verifier +
             '\nverify_bundle "$@"', "bundle-test", module,
             str(self.root / f"{store}.p12"), self.alias, "STORE_TEST_PASSWORD"],
            cwd=self.cwd, env=self.environment,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )

    def test_accepts_signed_bundle_for_each_separate_app(self):
        for module in ("niknolig", "niknolig-defense"):
            self.prepare_bundle(self.signed, module)
            result = self.verify(module)
            with self.subTest(module=module):
                self.assertEqual(0, result.returncode, result.stdout)

    def test_rejects_missing_empty_and_multiple_bundles(self):
        self.assertNotEqual(0, self.verify().returncode)
        bundle = self.prepare_bundle(self.signed)
        bundle.write_bytes(b"")
        self.assertNotEqual(0, self.verify().returncode)
        shutil.copyfile(self.signed, bundle)
        shutil.copyfile(self.signed, bundle.with_name("extra.aab"))
        self.assertNotEqual(0, self.verify().returncode)

    def test_rejects_unsigned_bundle(self):
        self.prepare_bundle(self.unsigned)
        self.assertNotEqual(0, self.verify().returncode)

    def test_rejects_wrong_upload_certificate_even_with_same_alias(self):
        self.prepare_bundle(self.signed)
        self.assertNotEqual(0, self.verify(store="other").returncode)

    def test_rejects_unsigned_additional_entries(self):
        bundle = self.prepare_bundle(self.signed)
        with zipfile.ZipFile(bundle, "a") as archive:
            archive.writestr("unsigned.txt", "Unverified content")
        self.assertNotEqual(0, self.verify().returncode)

    def test_rejects_tampered_signed_content(self):
        bundle = self.prepare_bundle(self.signed)
        with zipfile.ZipFile(self.signed) as source, zipfile.ZipFile(bundle, "w") as target:
            for entry in source.infolist():
                data = source.read(entry.filename)
                target.writestr(entry, b"Tampered" if entry.filename == "payload.txt" else data)
        self.assertNotEqual(0, self.verify().returncode)


class StorePreparationTests(unittest.TestCase):
    def test_publish_rejects_existing_release_tag_before_creating_draft(self):
        workflow = WORKFLOW.read_text()
        publish = workflow.split("- name: Create checksums and draft release", 1)[1]
        self.assertIn(
            'gh api "repos/$GITHUB_REPOSITORY/git/matching-refs/tags/$RELEASE_TAG"',
            publish,
        )
        self.assertIn(
            'any(.[]; .ref == ("refs/tags/" + env.RELEASE_TAG))',
            publish,
        )
        self.assertIn('if [[ "$existing_tag" == "true" ]]', publish)
        self.assertLess(publish.index("existing_tag="), publish.index("gh release create"))

    def test_separate_bundles_built_verified_then_uploaded_without_store_access(self):
        workflow = WORKFLOW.read_text()
        verification = workflow.index("- name: Verify package identities and release signatures")
        for module, alias, secret in (
            ("niknolig", "niknolig", "NIKNOLIG_RELEASE"),
            ("niknolig-defense", "niknolig-defense", "NIKNOLIG_DEFENSE_RELEASE"),
        ):
            with self.subTest(module=module):
                self.assertIn(f":{module}:bundleRelease", workflow)
                self.assertIn(
                    f'verify_bundle {module} "${secret}_STORE_FILE" \\\n'
                    f'            "${secret}_KEY_ALIAS" {secret}_STORE_PASSWORD',
                    workflow,
                )
                self.assertIn(f"{secret}_KEY_ALIAS: {alias}", workflow)
                self.assertIn(f"name: {module}-store-aab-", workflow)
                upload = workflow.index(f"path: apps/{module}/build/outputs/bundle/release/*.aab")
                self.assertLess(verification, upload)
                self.assertIn("retention-days: 14", workflow[upload:upload + 160])
        self.assertIn("contents: read", workflow)
        publish = workflow.index("\n  publish-release:")
        self.assertNotIn("contents: write", workflow[:publish])
        self.assertEqual(1, workflow.count("contents: write"))
        self.assertNotIn("androidpublisher", workflow.lower())
        self.assertNotIn("fastlane", workflow.lower())
        self.assertNotIn("PLAY_SERVICE_ACCOUNT", workflow)


class DraftReleaseTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="niknolig-draft-test-")
        self.addCleanup(self.directory.cleanup)
        self.cwd = Path(self.directory.name)
        self.artifacts = {
            "niknolig-release-apk/app.apk": ("niknolig-release.apk", b"niknolig apk"),
            "niknolig-defense-release-apk/app.apk": ("niknolig-defense-release.apk", b"defense apk"),
            "niknolig-store-aab-commit/app.aab": ("niknolig-release.aab", b"niknolig aab"),
            "niknolig-defense-store-aab-commit/app.aab": ("niknolig-defense-release.aab", b"defense aab"),
        }
        for source, (_, content) in self.artifacts.items():
            path = self.cwd / "artifacts" / source
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        gh = self.cwd / "gh"
        gh.write_text(
            "#!/bin/bash\n"
            'if [[ "$1" == api ]]; then\n'
            '  [[ "${MOCK_API_FAILURE:-0}" == 0 ]] || exit 1\n'
            '  echo "${MOCK_EXISTING_TAG:-false}"\n'
            'elif [[ "$1" == release && "$2" == create ]]; then\n'
            '  printf "%s\\0" "$@" > "$PWD/gh-invocation"\n'
            'else\n'
            '  exit 1\n'
            'fi\n'
        )
        gh.chmod(0o755)
        step = WORKFLOW.read_text().split("- name: Create checksums and draft release", 1)[1]
        self.script = textwrap.dedent(step.split("run: |\n", 1)[1].split("\n      - name:", 1)[0])
        self.env = {
            **os.environ,
            "PATH": f"{self.cwd}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_REPOSITORY": "example/repository",
            "GITHUB_RUN_ID": "123",
            "RELEASE_SHA": "0123456789abcdef",
            "RELEASE_TAG": "v1.2.3",
            "MOCK_EXISTING_TAG": "false",
            "MOCK_API_FAILURE": "0",
        }

    def run_publish(self, **env):
        return subprocess.run(
            ["bash"], input=self.script, text=True, capture_output=True,
            cwd=self.cwd, env={**self.env, **env}, timeout=10,
        )

    def test_draft_receives_four_artifacts_and_matching_checksums(self):
        result = self.run_publish()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        args = (self.cwd / "gh-invocation").read_bytes().decode().split("\0")[:-1]
        names = {name for name, _ in self.artifacts.values()}
        self.assertEqual(
            ["release", "create", "v1.2.3"],
            args[:3],
        )
        self.assertEqual(
            {f"release/{name}" for name in names | {"SHA256SUMS"}},
            set(args[3:8]),
        )
        self.assertEqual(
            ["--repo", "example/repository", "--target", "0123456789abcdef",
             "--title", "v1.2.3", "--draft", "--notes",
             "Signed release artifacts built by workflow run 123. Verify with SHA256SUMS."],
            args[8:],
        )
        release = self.cwd / "release"
        self.assertEqual(names | {"SHA256SUMS"}, {path.name for path in release.iterdir()})
        expected = {}
        for name, content in self.artifacts.values():
            self.assertEqual(content, (release / name).read_bytes())
            expected[name] = hashlib.sha256(content).hexdigest()
        lines = (release / "SHA256SUMS").read_text().splitlines()
        self.assertEqual(len(expected), len(lines))
        self.assertEqual(expected, dict(line.split("  ", 1)[::-1] for line in lines))

    def test_invalid_or_existing_tags_and_api_failures_prevent_release(self):
        for env in (
            {"RELEASE_TAG": ""},
            {"RELEASE_TAG": "v1.2"},
            {"RELEASE_TAG": "v1.2.3-extra"},
            {"MOCK_EXISTING_TAG": "true"},
            {"MOCK_API_FAILURE": "1"},
        ):
            with self.subTest(env=env):
                result = self.run_publish(**env)
                self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertFalse((self.cwd / "gh-invocation").exists())

    def test_each_missing_artifact_prevents_release(self):
        for source in self.artifacts:
            with self.subTest(source=source):
                path = self.cwd / "artifacts" / source
                content = path.read_bytes()
                path.unlink()
                result = self.run_publish()
                self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertFalse((self.cwd / "gh-invocation").exists())
                path.write_bytes(content)
                shutil.rmtree(self.cwd / "release")


if __name__ == "__main__":
    unittest.main()
