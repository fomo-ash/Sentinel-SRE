# Skill-first release

The Sentinel investigation skill can interpret a user-supplied JSON report without a published Python package. It does not connect ChatGPT to an application or grant action authority. Users who want the read-only CLI must install a matching local wheel and configure their own sources. Keep the package-name install link out of skill announcements until PyPI publication is verified.

## Build the two archives

From the repository root, run `python plugin/build.py`. It reads the canonical `skills/sentinel-investigate/` folder and writes:

- `dist/sentinel-investigate-skill.zip` for ChatGPT Skills workspace upload.
- `dist/sentinel-investigate-plugin-0.1.0.zip` for a public skills-only plugin submission. Its portable manifest, listing icon, and skill are at the ZIP root.

Run the skill validator on `skills/sentinel-investigate/`, inspect both ZIP contents, and test the skill with an exported `sentinel demo --format json` report. The demo report has a formal diagnosis and cited evidence, but no live `hypothesis_assessments` or linked `next_checks`; the skill must not invent those fields.

## Workspace skill first

In an eligible ChatGPT workspace, open **Plugins → Skills → Add → Upload from your computer** and select the skill ZIP. Test it with an attached Sentinel JSON report. The workspace owner can then share the installed skill with permitted teammates or copy its sharing link. A workspace link is governed by that workspace's access settings; it is not a public directory listing.

## Public listing next

The separate plugin ZIP supplies listing metadata and an icon. Public submission uses the Plugins dashboard's **Upload new or existing plugin → Skills only** path, automated scans, developer identity verification, and review. A skills-only public submission may be limited to eligible publishers. Publish and share a directory link only after the dashboard shows approval and publication. [Submission guide](https://developers.openai.com/plugins/deploy/submission) [Submission errors](https://developers.openai.com/plugins/deploy/submission-errors)

The listing should describe the skill as evidence-led report interpretation and read-only next checks. Do not claim automatic application access, production remediation, general root-cause accuracy, operator time savings, or a measured competitor advantage. [Benchmark claim gate](BENCHMARK.md)
