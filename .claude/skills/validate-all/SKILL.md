---
name: validate-all
description: Use to validate the whole FareWatch system in one go — runs infra, db, kafka, n8n, pipeline and dashboard checks in order and prints one summary table.
---

# validate-all

Run from the repository root after `make up && make seed` (or `make validate`):

```bash
python3 .claude/skills/validate-all/check.py --json validation/results.json --summary validation/summary.md
python3 .claude/skills/validate-all/check.py --only infra,db     # a subset, same order
```

Order: `validate-infra` → `validate-db` → `validate-kafka` → `validate-n8n` → `validate-pipeline` → `validate-dashboard`. If validate-infra has a FAIL, the other skills are marked "not run" and the command exits 1.

Output: each skill's PASS/FAIL/SKIP lines, then one Markdown table (PASS/FAIL/SKIP/time per skill and a total), then every FAIL and SKIP line with its evidence. `--summary` writes the table and details to a file (CI uploads it). Exit code is 1 on any FAIL.

Each skill can also be run alone. See `docs/VALIDATION.md` for how to read failures.
