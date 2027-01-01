# Python package, build hook, and datasets

The `python/` directory is the distribution root for `sentinel-sre`. Its runtime package is under [`src/sentinel/`](src/sentinel/README.md); optional history search is under [`retrieval/`](retrieval/README.md); the [`evaluation/`](evaluation/CODE_GUIDE.md) and [`tests/`](tests/README.md) directories are developer tools.

| File or directory | Purpose and important behavior |
| --- | --- |
| `pyproject.toml` | Names the `0.1.0a1` alpha and Python 3.11+ requirement, declares runtime and optional extras, and registers `sentinel` and `sentinel-mcp` command entry points. Hatchling builds platform wheels through a custom hook; the native mock executable is included in wheels. |
| `hatch_build.py` | Custom wheel hook that compiles the Go mock service for the build platform, places it in package data, and fails the build if the binary cannot be produced. Source builds therefore require Go; a matching prebuilt wheel does not. |
| `PACKAGE_README.md` | Metadata page shown by package indexes. It describes the alpha quickstart and scope. This page should match the public release status before publication. |
| `LICENSE` | MIT license for the Python distribution. The repository and Go service carry their corresponding license files. |
| `history/incidents_v1.jsonl` | Separate fictional resolved-incident corpus used by optional retrieval. It is not the evaluation answer key. [History provenance](history/README.md). |
| `evaluation/*.jsonl` | Frozen synthetic evaluation inputs and labels, separated from retrieval history. [Evaluation code](evaluation/CODE_GUIDE.md). |
| `dist/` | Local build outputs. A file here is not evidence that its commit was published or that it contains later source changes. Match wheel OS and CPU architecture. |

The package workflow in [`.github/workflows/package.yml`](../.github/workflows/README.md) builds a source distribution and platform wheels, installs and exercises them outside the checkout, and runs tests. Publishing is a separate opt-in workflow dispatch on `main` with the `pypi` environment. The [alpha release guide](../docs/ALPHA_RELEASE.md) records prerequisites and clean-install verification.
