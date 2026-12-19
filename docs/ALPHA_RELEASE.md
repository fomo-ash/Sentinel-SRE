# Alpha package release

The first public package is `sentinel-sre` version `0.1.0a1`, licensed under MIT. Its audience is SRE trainees, platform teams running drills, and developers evaluating incident workflows.

The platform and publication notes below are the recorded packaging checkpoint at commit `1e62ce1`, not a live CI or PyPI status. Recheck all platform jobs and publication prerequisites on the release commit before publishing. The current work and open gates are in the [phase index](PHASE_INDEX.md).

## Included behavior

`sentinel doctor` checks the installed mock executable and a real diagnostic read. `sentinel scenarios` lists the embedded fixtures. `sentinel demo` starts a disposable local service and prints an investigation. `sentinel demo --format json` exports the report. `sentinel demo --remediate` collects an interactive decision for the allowlisted synthetic action. The demo state and process are removed when it exits. Durable exercises use `sentinel investigate` with the existing checkpoint options and private local state.

The fixture observations, deterministic diagnosis policy, and remediation allowlist are explicit parts of this release. Runtime credentials, operator identity, state directories, thread IDs, and allocated demo ports are generated or configured. Optional model diagnosis and retrieval use the separately documented provider and model settings.

## Build and verify

From `python/`, run `python -m build`, then `python -m twine check dist/*`. A source build compiles the Go service and includes it in a native wheel. Prebuilt native wheels run without a Go installation. The source archive includes Go sources and the synthetic history corpus.

The GitHub workflow builds Windows x64, Linux x64, and macOS arm64 wheels. Each job installs the actual wheel, exercises it outside the checkout, verifies bundled history, and runs Python and Go tests. Cross-platform results need a successful Actions run before publication.

The local Windows wheel was built from the source archive and passed Twine metadata validation. A fresh virtual environment installed the wheel with its declared SQLite and MCP dependencies. Outside the checkout, version output, doctor, fixture listing, text and JSON demos, private state provisioning, and loading all 101 historical records passed. `pip check` found no broken requirements.

The repository Python suite passed all 327 tests. Ruff lint and formatting checks passed for source, tests, retrieval, evaluation, and the packaging hook.

The package workflow at commit `1e62ce1` passed Windows x64 and Linux x64 builds, clean wheel installation and demo checks, Python tests, and Go race tests. The macOS job is queued on GitHub's hosted runner. Publication requires that job to finish and the PyPI account to be configured. [Platform build run](https://github.com/fomo-ash/Sentinel-SRE/actions/runs/49753652494)

## Publish

Create a PyPI account and configure two-factor authentication. Add a pending Trusted Publisher for the project with these values.

| Setting | Value |
| --- | --- |
| Project | `sentinel-sre` |
| GitHub owner | `fomo-ash` |
| Repository | `Sentinel-SRE` |
| Workflow | `package.yml` |
| Environment | `pypi` |

After the branch is reviewed and merged, run the package workflow on `main` with its publish input enabled. The publishing job waits for all platform jobs to pass. PyPI stores each uploaded version permanently, so choose a new version for later releases. [Trusted Publishing guide](https://packaging.python.org/en/latest/guides/publishing-package-distribution-releases-using-github-actions-ci-cd-workflows/)

Once uploaded, verify `pip install 'sentinel-sre[sqlite]==0.1.0a1'` in a fresh environment and follow the package quickstart. Version `0.1.0a1` is an alpha prerelease and requires explicit selection where an installer otherwise prefers stable versions.
