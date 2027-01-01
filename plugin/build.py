"""Build workspace skill and public plugin ZIPs from one skill source."""

import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    plugin = root / "plugin"
    skill = root / "skills" / "sentinel-investigate"
    manifest = plugin / "plugin.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data["name"] != skill.name:
        raise ValueError("Plugin and skill names differ")
    dist = root / "dist"
    dist.mkdir(exist_ok=True)
    skill_output = dist / f"{data['name']}-skill.zip"
    with ZipFile(skill_output, "w", compression=ZIP_DEFLATED) as archive:
        archive.write(skill / "SKILL.md", f"{skill.name}/SKILL.md")
        archive.write(skill / "LICENSE", f"{skill.name}/LICENSE")
    output = dist / f"{data['name']}-plugin-{data['version']}.zip"
    entries = {
        "plugin.json": manifest,
        "assets/sentinel.svg": plugin / "assets" / "sentinel.svg",
        "skills/sentinel-investigate/SKILL.md": skill / "SKILL.md",
        "skills/sentinel-investigate/LICENSE": skill / "LICENSE",
    }
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for name, source in entries.items():
            archive.write(source, name)
    print(skill_output)
    print(output)


if __name__ == "__main__":
    main()
