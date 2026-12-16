"""Build the local Go simulator into each native Python wheel."""

import os
import platform
import subprocess
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        root = Path(self.root)
        source = root.parent / "services" / "mock-service"
        if not source.is_dir():
            source = root / "mock-service"
        system = platform.system()
        machine = platform.machine().lower()
        architecture = {
            "amd64": "amd64",
            "x86_64": "amd64",
            "arm64": "arm64",
            "aarch64": "arm64",
        }.get(machine)
        if architecture is None or system not in ("Windows", "Darwin", "Linux"):
            raise RuntimeError(
                "Supported wheel targets are Windows, macOS, and Linux on x64 or arm64"
            )
        suffix = ".exe" if system == "Windows" else ""
        binary = root / ".build" / f"sentinel-mock{suffix}"
        binary.parent.mkdir(exist_ok=True)
        env = {
            **os.environ,
            "CGO_ENABLED": "0",
            "GOARCH": architecture,
            "GOOS": {"Windows": "windows", "Darwin": "darwin", "Linux": "linux"}[
                system
            ],
        }
        subprocess.run(
            ["go", "build", "-trimpath", "-o", str(binary), "./cmd/server"],
            cwd=source,
            env=env,
            check=True,
        )
        if system == "Linux":
            tag = "manylinux_2_17_" + (
                "x86_64" if architecture == "amd64" else "aarch64"
            )
        elif system == "Darwin":
            tag = "macosx_11_0_" + ("x86_64" if architecture == "amd64" else "arm64")
        else:
            tag = "win_amd64" if architecture == "amd64" else "win_arm64"
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{tag}"
        build_data["force_include"][str(binary)] = f"sentinel/bin/sentinel-mock{suffix}"
        fixtures = source / "internal" / "incidents" / "fixtures"
        build_data["force_include"][str(fixtures / "health_v1.json")] = (
            "sentinel/data/health_v1.json"
        )
