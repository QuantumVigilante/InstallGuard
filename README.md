# InstallGuard

**Checkmate AI Security Hackathon · Track 03 · Secure Your Project with Checks**

InstallGuard runs newly declared npm and Python dependencies inside a disposable Chainguard Checks microVM. It reports the manifest line, package, observed behavior and proposed fix so a reviewer or coding agent can act before merge.

## Install in three steps

1. Enable [Chainguard Checks](https://www.chainguard.dev/docs/chainguard/checks/getting-started) for the destination repository. Run `chainctl develop init` if needed and grant the Chainguard GitHub App access.
2. From this checkout, copy the entire runtime into a repository with no existing Checks configuration.

   ```sh
   cp -R .chainguard /path/to/repository/
   cd /path/to/repository
   chainctl checks validate .
   ```

3. Commit the folder on a branch, push and open a pull request. Inspect **Chainguard Checks (presubmit)** and the **ci / installguard** job. To enforce the verdict, require the presubmit summary on the default branch.

The standard-library Python runtime lives inside [ci.yaml](.chainguard/ci.yaml). The single-file layout rejects standalone Python files under `.chainguard/`. No API key, demo files or project configuration are required. For repositories with existing Checks, integrate the job and its packages into the existing layout.

## What runs

On a PR, InstallGuard compares the test merge against `CHAINGUARD_BASE_REVISION`, the first parent observed in the live smoke test. Local fallbacks use base refs, common main or master branches and the preceding commit. With no usable base or no changed declarations it exits successfully before provisioning installers.

It compares changed lines against previous declarations in tracked files at any depth.

- **npm** covers dependencies, devDependencies and optionalDependencies in package.json, including scopes and relative file paths.
- **Python** covers requirements text files and standard project dependency arrays and optional groups in pyproject.toml. Complex requirements directives and nonstandard TOML layouts have limited coverage.

For each candidate, the Check creates a temporary project, separate home, unique decoy credentials and an npm cache or Python virtual environment. It allows HTTPS egress to registry.npmjs.org, pypi.org and files.pythonhosted.org. It traces installer descendants with strace. If tracing fails its startup probe, Node preload hooks or Python audit hooks record runtime events. The installer gets a 45-second deadline per package. The Check removes its temporary tree after each attempt.

## Reading findings

| Rule | Severity | Observed signal |
| --- | --- | --- |
| IG001 | Critical | Open of a decoy AWS, SSH, Kubernetes, .env or secrets file |
| IG002 | Critical | Attempt to execute a network tool or suspicious shell command |
| IG003 | Critical | Connection outside the permitted destinations, including denied attempts |
| IG004 | High | Open for writing in the checkout, /etc or selected shell profiles |
| IG005 | High | Installer deadline exceeded |
| IG006 | High | Installation or monitoring could not be verified |

A finding exits 1. Review the evidence, remove or replace the dependency and refresh the lockfile. For a reviewed false positive, put one package name per line in a root `.installguardignore`. Comments start with `#`. An entry skips the package across versions and manifests, so review changes to that file alongside dependency updates.

```text
# Reviewed by the project maintainer
@your-scope/example
```

## Best Save demonstration

**The Best Save PR uses a planted, harmless local package.** The [npm fixture](demo/evil-npm-pkg/postinstall.js) reads only a generated AWS decoy and attempts `curl --version`. It sends no credentials. The [Python fixture](demo/evil-py-pkg/setup.py) reads the generated SSH and .env decoys during its build. Both fixtures check the temporary home path before reading files.

Add the following root package.json on a demo branch to exercise the npm fixture.

```json
{
  "dependencies": {
    "evil-npm-pkg": "file:./demo/evil-npm-pkg"
  }
}
```

Expect IG001 and IG002 at `package.json:3`. Replace the manifest with `{"private":true}` and push again. The corrected PR should report zero new dependencies and pass.

## Verification and limits

Run `python3 -B -m unittest discover -s tests -v` in a disposable Linux environment with Python 3.12, venv, Git, Node, npm, strace and registry access. Tests exercise real ms and six installs, both fixtures, forced fallback monitoring, diff handling, timeouts and ignore rules. The test harness supports an unauthenticated workspace proxy.

The microVM provides isolation. Temporary directories alone cannot contain arbitrary install scripts. Packages in one job share the VM. Review edits to the Check itself. Findings describe observed actions and can include unsuccessful attempts. Hooks have less visibility into native code than syscall tracing. Shared registry IPs, DNS changes, unexecuted code paths and differences between fresh resolution and a lockfile can affect results. Lockfile-only changes are outside the scan. Python uses pip with --no-deps. A passing result covers only behavior observed during installation.
