# Example Datasets

All starter fixtures in this directory are original, project-authored OpenTrace examples (never copied or scraped from external benchmarks).

| File | Description | Provenance / Status |
|---|---|---|
| [`qwen-starter-demo.jsonl`](qwen-starter-demo.jsonl) | Small bilingual/format-compliance & refusal smoke suite (5 canonical cases) | `agent-drafted, pending owner review` (Apache-2.0, `M2-05`) |

## Provenance Requirement

When importing any dataset into OpenTrace via `POST /api/v1/datasets/{dataset_id}/versions`, always supply:

```json
{
  "author": "your-name-or-team",
  "license": "Apache-2.0 (or your internal/dataset license note)",
  "review_status": "agent-drafted, pending owner review"
}
```
