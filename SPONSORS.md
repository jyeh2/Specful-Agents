# Sponsors and how Specful uses them

Updated 2026-12-15 from the official problem statement. **Track 4: AI Code
Review and Governance.** Cognee and Entire are required for every team; Snyk
is a bonus (5% of the score).

| Sponsor | What it does (check this) | Possible fit |
|---|---|---|
| **Cognee** (required) | Graph + vector memory: `remember`, `recall`, `improve`, `forget`; MCP server. | **The memory** (`tasks/09-memory.md`, `DESIGN.md` 7c): lessons from verdicts, incident notes and Entire checkpoint excerpts, recalled into agent prompts and `specful ask`; `feedback` uses `improve`. Stretch: MCP server, review ontology. |
| **Entire** (required) | Links coding-agent sessions to commits as checkpoints (`refs/entire/checkpoints/`), with `checkpoint explain`, `search`, Trails. | **How Specful was built** (`DESIGN.md` 7d): one decision checkpoint in the demo, and its excerpt loaded into Cognee so Specful can explain its own development. Stretch: a Trail with review agents. Checkpoints are public, so keep graders and HKN out of tracked sessions. |
| **Snyk** | Security scanning of code and dependencies (CLI, MCP server). | **Chosen 2026-12-15: "Snyk finding → verified agent fix"** (`tasks/08-security.md`). Snyk finds the issue, an agent fixes it, and the judge accepts only when the finding is gone, no new finding appeared, and behaviour is unchanged. Later: safe dependency upgrades, and comparing what Snyk finds with what manual review found (for the pitch). Now a **stretch goal**. Required either way: scan this repo with Snyk and fix the findings. |
| **AIsa** | Not in the problem statement. | None planned. |
| **Ludyte** | Not in the problem statement. | None planned. |
