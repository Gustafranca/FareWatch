---
name: validate-n8n
description: Use to check FareWatch's n8n workflows — JSON well formed, node types installed, clean import, expected workflows active, error workflow wired, credentials present by name.
---

# validate-n8n

Run from the repository root after `make up && make seed`:

```bash
python3 .claude/skills/validate-n8n/check.py              # add --json out.json to save results
```

Checks:

- `n8n.file.<NN>_<role>`: the six files from docs/PLAN.md §1 exist (01 collector, 02 normalizer, 03 analyst, 04 advisor, 05 publisher, 99 error handler). A missing one is SKIP "not built yet (Phase N)".
- `n8n.json.<file>`: valid JSON with `name`, `nodes` and `connections`, and no connection from an unknown node.
- `n8n.node_types.<file>`: every node `type` is installed in the running n8n (`n8n export:nodes`).
- `n8n.import.<file>`: `n8n import:workflow` succeeds in a one-off container on a scratch **sqlite** database. The real n8n database is not touched.
- `n8n.active.<role>`: the workflow is loaded in n8n, and is active if it has a trigger. The list of workflows that must be active comes from `n8n/scripts/import.sh`. The error handler only needs to be loaded.
- `n8n.error_handler.<role>`: `settings.errorWorkflow` in n8n points at the error handler's id.
- `n8n.credential.<name>`: every credential defined in `n8n/scripts/render_credentials.js` exists with that name and type. Only `name, type` are selected from `credentials_entity`; credential data is never read.

Read-only against the main stack. A failing check is a finding: report it, do not edit workflows to make it pass.
