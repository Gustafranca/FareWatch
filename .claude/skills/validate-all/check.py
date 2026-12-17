#!/usr/bin/env python3
"""validate-all: run every validation skill in dependency order and print one summary table.

Order: infra -> db -> kafka -> n8n -> pipeline -> dashboard. If validate-infra has any FAIL the
rest is not run (nothing downstream can be trusted without the stack).

  python3 .claude/skills/validate-all/check.py [--json results.json] [--summary summary.md] [--only db,kafka]
"""
import argparse
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "scripts" / "validation"))
from fwcheck import counts, load_skill, write_json  # noqa: E402

ORDER = ["validate-infra", "validate-db", "validate-kafka", "validate-n8n", "validate-pipeline", "validate-dashboard"]


def table(rows: list[tuple[str, dict, float, str]]) -> str:
    lines = ["| Skill | PASS | FAIL | SKIP | Time | Result |", "|---|---:|---:|---:|---:|---|"]
    for name, c, secs, res in rows:
        lines.append(f"| {name} | {c['PASS']} | {c['FAIL']} | {c['SKIP']} | {secs:.0f}s | {res} |")
    tot = {k: sum(r[1][k] for r in rows) for k in ("PASS", "FAIL", "SKIP")}
    lines.append(f"| **total** | {tot['PASS']} | {tot['FAIL']} | {tot['SKIP']} | {sum(r[2] for r in rows):.0f}s | "
                 f"{'**FAIL**' if tot['FAIL'] else 'PASS'} |")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", help="write every check result to this file")
    ap.add_argument("--summary", help="write the summary table and every FAIL/SKIP line (Markdown) to this file")
    ap.add_argument("--only", help="comma-separated subset, e.g. infra,db")
    args = ap.parse_args()
    order = ORDER if not args.only else [f"validate-{s.strip().removeprefix('validate-')}" for s in args.only.split(",")]

    all_results, rows = [], []
    stopped = None
    for name in ORDER:
        if name not in order:
            continue
        if stopped:
            rows.append((name, {"PASS": 0, "FAIL": 0, "SKIP": 0}, 0.0, f"not run ({stopped})"))
            continue
        t0 = time.monotonic()
        results = load_skill(name).SUITE.run()
        print()
        all_results += results
        c = counts(results)
        rows.append((name, c, time.monotonic() - t0, "FAIL" if c["FAIL"] else "PASS"))
        if name == "validate-infra" and c["FAIL"]:
            stopped = "validate-infra failed"

    summary = table(rows)
    print("== validate-all summary\n" + summary)
    notable = [r for r in all_results if r.status != "PASS"]
    if notable:
        print("\nFAIL and SKIP details:")
        for r in notable:
            print(r.line())
    if args.json:
        write_json(all_results, args.json)
    if args.summary:
        p = pathlib.Path(args.summary)
        p.parent.mkdir(parents=True, exist_ok=True)
        detail = "\n".join(f"- `{r.status}` **{r.name}**: {r.evidence}" + (f" (`{r.cmd}`)" if r.cmd else "") for r in notable)
        p.write_text(f"# FareWatch validation\n\n{summary}\n\n## FAIL and SKIP\n\n{detail or 'none'}\n")
    return 1 if any(r.status == "FAIL" for r in all_results) or stopped else 0


if __name__ == "__main__":
    sys.exit(main())
