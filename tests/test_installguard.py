"""Run the exact embedded InstallGuard runtime against temporary Git repositories."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".chainguard/ci.yaml"
SOURCE = CONFIG.read_text().split("      python3 -I - <<'PYTHON'\n", 1)[1].rsplit("      PYTHON\n", 1)[0]
SOURCE = "\n".join(line.removeprefix("      ") for line in SOURCE.splitlines()) + "\n"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True, stderr=subprocess.PIPE).strip()


class InstallGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory(prefix="installguard-tests-")
        cls.addClassCleanup(cls.scratch.cleanup)
        cls.runtime = Path(cls.scratch.name) / "runtime.py"
        cls.runtime.write_text(SOURCE)
        spec = importlib.util.spec_from_file_location("installguard_runtime", cls.runtime)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        cls.module = module

    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=self.scratch.name)
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.name", "InstallGuard Tests")
        git(self.repo, "config", "user.email", "installguard@example.invalid")
        (self.repo / "README.md").write_text("# Test\n")
        self.commit()
        self.base = git(self.repo, "rev-parse", "HEAD")
        self.env = dict(os.environ, CHAINGUARD_BASE_REVISION=self.base)

    def commit(self):
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "Test fixture")

    def write(self, name, source):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)

    def npm_manifest(self, name, version):
        self.write("package.json", json.dumps({"dependencies": {name: version}}, indent=2) + "\n")

    def fixture(self, name):
        shutil.copytree(ROOT / "demo" / name, self.repo / name)

    def run_check(self):
        # The development Cloud workstation reaches public registries through its
        # configured proxy. Add that route only in the test harness. The Check's
        # actual runtime strips inherited proxies from the installer environment.
        launcher = """
import os
import runpy
import socket
import sys
from urllib.parse import urlsplit

runtime = runpy.run_path(sys.argv[1])
scope = runtime["main"].__globals__
original_env = scope["installer_env"]
original_addresses = scope["registry_addresses"]
proxies = {}
peers = set()
for key in ("HTTP_PROXY", "HTTPS_PROXY"):
    value = os.environ.get(key)
    if not value:
        continue
    url = urlsplit(value)
    if not url.hostname or url.username is not None:
        continue
    proxies[key] = value
    port = url.port or (443 if url.scheme == "https" else 80)
    peers.add((url.hostname, port))
    for entry in socket.getaddrinfo(url.hostname, port, type=socket.SOCK_STREAM):
        peers.add((entry[4][0], port))

scope["installer_env"] = lambda sandbox: original_env(sandbox) | proxies
scope["registry_addresses"] = lambda: original_addresses() | peers
sys.exit(runtime["main"]())
"""
        process = subprocess.run([sys.executable, "-I", "-c", launcher, str(self.runtime)], cwd=self.repo,
                                 env=self.env, text=True, capture_output=True, timeout=100)
        return process.returncode, process.stdout + process.stderr

    def assert_pass(self, output, count):
        code, log = output
        self.assertEqual(code, 0, log)
        self.assertIn("STATUS: PASS", log)
        self.assertIn(count, log)

    def test_blocked_network_and_persistence(self):
        trace = [
            '123 connect(3, {sa_family=AF_INET, sin_port=htons(0), sin_addr=inet_addr("192.0.2.1")}, 16) = 0',
            '123 connect(3, {sa_family=AF_INET, sin_port=htons(443), sin_addr=inet_addr("192.0.2.1")}, 16) = -1 EACCES',
            '123 openat(AT_FDCWD, "/etc/example", O_WRONLY|O_CREAT, 0600) = -1 EACCES',
            '123 openat(AT_FDCWD, ".npmrc", O_RDONLY) = 3',
            '123 openat(AT_FDCWD, ".env", O_RDONLY) = 3',
        ]
        sandbox = self.repo.parent / "sandbox"
        events = self.module.trace_events(trace, sandbox / "project")
        rules = [self.module.classify(event, sandbox, self.repo, set()) for event in events]
        self.assertEqual(rules, ["IG003", "IG004", None, "IG001"])

    def test_timeout_terminates_process(self):
        result = self.module.run_bounded(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            self.repo, self.env, self.repo / "timeout.log", time.monotonic() + 0.1,
        )
        self.assertIsNone(result)

    def test_single_commit_without_base(self):
        self.env.pop("CHAINGUARD_BASE_REVISION")
        self.assert_pass(self.run_check(), "no usable base revision")

    def test_fast_path_with_no_manifests(self):
        self.write("README.md", "Updated docs\n")
        self.commit()
        start = time.monotonic()
        self.assert_pass(self.run_check(), "0 new dependencies")
        self.assertLess(time.monotonic() - start, 2)

    def test_untouched_legacy_dependency(self):
        self.npm_manifest("legacy", "file:./does-not-exist")
        self.commit()
        self.env["CHAINGUARD_BASE_REVISION"] = git(self.repo, "rev-parse", "HEAD")
        self.write("package.json", '{\n  "name": "changed",\n  "dependencies": {"legacy": "file:./does-not-exist"}\n}\n')
        self.commit()
        self.assert_pass(self.run_check(), "0 new dependencies")

    def test_merge_base_revision_and_exact_lines(self):
        git(self.repo, "switch", "-c", "feature")
        self.write("sub/package.json", '{\n "optionalDependencies": {\n  "@scope/pkg": "1.2.3"\n }\n}\n')
        self.write("config/extra-requirements.txt", "# comment\n-e ./local # comment\n")
        self.write("pyproject.toml", '[project]\nname = "demo"\ndependencies = [\n "idna>=3",\n]\n[project.optional-dependencies]\ntest = ["six==1.17.0"]\n')
        self.commit()
        git(self.repo, "switch", "main")
        self.write("README.md", "Base branch advance\n")
        self.commit()
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "merge", "--no-ff", "feature", "-m", "Test merge")
        script = ("import runpy; m=runpy.run_path(" + repr(str(self.runtime)) + "); "
                  "print([(p.name, p.line, p.spec) for p in m['dependency_diff'](m['base_revision']())[1]])")
        raw = subprocess.check_output([sys.executable, "-c", script], cwd=self.repo, text=True,
                                      env=dict(self.env, CHAINGUARD_BASE_REVISION=base))
        self.assertIn("('@scope/pkg', 3, '1.2.3')", raw)
        self.assertIn("('local', 2, '-e ./local')", raw)
        self.assertIn("('idna', 4, 'idna>=3')", raw)
        self.assertIn("('six', 7, 'six==1.17.0')", raw)

    def test_real_benign_npm_ms(self):
        self.npm_manifest("ms", "2.1.3")
        self.commit()
        self.assert_pass(self.run_check(), "1 packages detonated")

    def test_real_benign_python_six(self):
        self.write("requirements.txt", "six==1.17.0\n")
        self.commit()
        self.assert_pass(self.run_check(), "1 packages detonated")

    def test_harmless_npm_demo(self):
        self.fixture("evil-npm-pkg")
        self.npm_manifest("evil-npm-pkg", "file:./evil-npm-pkg")
        self.commit()
        code, log = self.run_check()
        self.assertEqual(code, 1, log)
        for expected in ("IG001", ".aws/credentials", "IG002", "curl", "package.json:3"):
            self.assertIn(expected, log)

    def test_harmless_python_demo(self):
        self.fixture("evil-py-pkg")
        self.write("requirements.txt", "# local fixture\n./evil-py-pkg\n")
        self.commit()
        code, log = self.run_check()
        self.assertEqual(code, 1, log)
        for expected in ("IG001", ".ssh/id_rsa", "requirements.txt:2"):
            self.assertIn(expected, log)

    def test_ignore_skips_allowlisted_package(self):
        self.npm_manifest("evil-npm-pkg", "file:./not-present")
        self.write(".installguardignore", "# reviewed\nevil-npm-pkg # fixture\n")
        self.commit()
        self.assert_pass(self.run_check(), "0 new dependencies")

    def force_ptrace_denial(self):
        fake = Path(self.scratch.name) / "strace"
        fake.write_text("#!/bin/sh\necho 'strace: ptrace: Operation not permitted' >&2\nexit 1\n")
        fake.chmod(0o700)
        self.addCleanup(fake.unlink)
        self.env["PATH"] = f"{fake.parent}:{self.env['PATH']}"

    def test_node_hook_fallback(self):
        self.force_ptrace_denial()
        self.fixture("evil-npm-pkg")
        self.npm_manifest("evil-npm-pkg", "file:./evil-npm-pkg")
        self.commit()
        code, log = self.run_check()
        self.assertEqual(code, 1, log)
        for expected in ("runtime hooks", "IG001", "IG002", "package.json:3"):
            self.assertIn(expected, log)

    def test_python_audit_hook_fallback(self):
        self.force_ptrace_denial()
        self.fixture("evil-py-pkg")
        self.write("requirements.txt", "./evil-py-pkg\n")
        self.commit()
        code, log = self.run_check()
        self.assertEqual(code, 1, log)
        for expected in ("runtime hooks", "IG001", ".ssh/id_rsa", "requirements.txt:1"):
            self.assertIn(expected, log)


if __name__ == "__main__":
    unittest.main()
