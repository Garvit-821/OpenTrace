# Experiment & Evaluation Findings

Use this folder to record every practical local-LLM evaluation run, model comparison, refusal behavior observation, and regression check run with OpenTrace (see [`../guide.md`](../guide.md)).

## Structure

- [`_template.md`](_template.md) — Copy this template when starting a new comparison (`YYYY-MM-DD-<experiment-slug>.md`).
- `runs/` — Raw JSON comparison reports emitted by evaluation scripts (`findings/runs/<timestamp>-comparison.json`).
- **One Markdown log per experiment:** commit the summary note + any notable behavioral diffs so you can compare findings across model revisions over time.

## Naming Convention

```text
findings/
├── README.md
├── _template.md
├── 2026-12-30-qwen25-7b-vs-heretic.md
└── runs/
    └── 20261230T032500Z-comparison.json
```

> **Privacy note:** Never paste real personal data, private keys, or secrets from `.env` into findings logs.
