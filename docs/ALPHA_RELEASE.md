# Alpha package release

The first public package is `sentinel-sre` version `0.1.0a1`, licensed under MIT. Its audience is SRE trainees, platform teams running drills, and developers evaluating incident workflows.

The 2027-01-01 local verification below was performed on the Windows `phase21/competitor-benchmark` checkout based on `e8431d0`, including the release preparation changes described here. It is not a cross-platform CI result. Recheck all platform jobs and publication prerequisites on the final release commit before publishing. The current work and open gates are in the [phase index](PHASE_INDEX.md).

## Included behavior

`sentinel doctor` checks the installed mock executable and a real diagnostic read. `sentinel scenarios` lists the embedded fixtures. `sentinel demo` starts a disposable local service and prints an investigation. `sentinel demo --format json` exports the report. `sentinel demo --remediate` collects an interactive decision for the allowlisted synthetic action. The demo state and process are removed when it exits. Durable exercises use `sentinel investigate` with the existing checkpoint options and private local state.

The fixture observations, deterministic diagnosis policy, and remediation allowlist are explicit parts of this release. Runtime credentials, operator identity, state directories, thread IDs, and allocated demo ports are generated or configured. Optional model diagnosis and retrieval use the separately documented provider and model settings.

## Build and verify

From `python/`, run `python -m build`, then `python -m twine check dist/*`. A source build compiles the Go service and includes it in a native wheel. Prebuilt native wheels run without a Go installation. The source archive includes Go sources and the synthetic history corpus.

The GitHub workflow builds Windows x64, Linux x64, and macOS arm64 wheels. Each job installs the actual wheel, exercises it outside the checkout, verifies bundled history, and runs Python and Go tests. Cross-platform results need a successful Actions run before publication.

On 2027-01-01, the clean Windows Python 3.13 environment passed 429 Python tests with 2 skips, Ruff lint and format checks, Go contract tests, and Go race tests. The source distribution built a Windows x64 wheel, and Twine accepted both archives. A fresh environment installed that wheel with SQLite and MCP extras. From outside the checkout, version output, doctor, fixture listing, JSON demo with a supported diagnosis and three reads, loading all 101 historical records, and `pip check` passed. The skill folder passed the skill validator; its ZIP contains the current instructions and license. The exported demo report was checked against the skill's diagnosis-only path: it has cited evidence and an unresolved question, but no live candidate assessments or linked checks.

The older package workflow at commit `1e62ce1` passed Windows x64 and Linux x64 builds, clean wheel installation and demo checks, Python tests, and Go race tests. Its recorded macOS result was pending at the time; this guide does not infer its current status. A new workflow run on the final commit is still required. [Historical platform build run](https://github.com/fomo-ash/Sentinel-SRE/actions/runs/49753652494)

## Publish

Create a PyPI account and configure two-factor authentication. Add a pending Trusted Publisher for the project with these values.

| Setting | Value |
| --- | --- |
| Project | `sentinel-sre` |
| GitHub owner | `fomo-ash` |
| Repository | `Sentinel-SRE` |
| Workflow | `package.yml` |
| Environment | `pypi` |

As of the 2027-01-01 PyPI index check, `sentinel-sre` had no matching published distribution. After the branch is reviewed and merged, run the package workflow on `main` with its publish input enabled. The publishing job waits for all platform jobs to pass. PyPI stores each uploaded version permanently, so choose a new version for later releases. [Trusted Publishing guide](https://packaging.python.org/en/latest/guides/publishing-package-distribution-releases-using-github-actions-ci-cd-workflows/)

Once uploaded, verify `pip install 'sentinel-sre[sqlite]==0.1.0a1'` in a fresh environment and follow the package quickstart. Version `0.1.0a1` is an alpha prerelease and requires explicit selection where an installer otherwise prefers stable versions.
