#!/usr/bin/env python3
"""validate-n8n: every workflow JSON in n8n/workflows/ is well formed, uses only node types
installed in the running n8n, and imports cleanly into a throwaway n8n (sqlite, nothing touches
the real n8n database); the expected workflows exist and are active; the error workflow is set
as each workflow's error handler; credentials exist by name (values are never read)."""
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "scripts" / "validation"))
from fwcheck import FAIL, NOT_BUILT, PASS, REPO, SKIP, Suite, check, named, pg_connect, sh  # noqa: E402

WF_DIR = REPO / "n8n" / "workflows"
CRED_DIR = REPO / "n8n" / "credentials"
RENDER_JS = REPO / "n8n" / "scripts" / "render_credentials.js"
IMPORT_SH = REPO / "n8n" / "scripts" / "import.sh"


def expected_credentials() -> list[tuple[str, str]]:
    """(name, type) of every credential `make seed` creates, read from the repo (never from n8n)."""
    out = []
    if RENDER_JS.exists():
        out += re.findall(r"id:\s*'[^']+',\s*name:\s*'([^']+)',\s*type:\s*'([^']+)'", RENDER_JS.read_text())
    for t in sorted(CRED_DIR.glob("*.template.json")) if CRED_DIR.is_dir() else []:
        d = json.loads(t.read_text())
        out += [(i.get("name"), i.get("type")) for i in (d if isinstance(d, list) else [d])]
    return out


def published_ids() -> set[str]:
    """Workflow ids that `make seed` activates (n8n publish:workflow in n8n/scripts/import.sh)."""
    if not IMPORT_SH.exists():
        return set()
    txt = IMPORT_SH.read_text()
    m = re.search(r"for id in ([^;]+);", txt)
    ids = set(m.group(1).split()) if m else set()
    return ids | set(re.findall(r"publish:workflow --id=(\w+)", txt))
# docs/PLAN.md section 1 (file prefix -> role, build phase, must be active). The error handler is
# triggered by n8n's Error Trigger, so it does not need to be active.
EXPECTED = {
    "01": ("collector", 2, True),
    "02": ("normalizer", 2, True),
    "03": ("analyst", 4, True),
    "04": ("advisor", 4, True),
    "05": ("publisher", 4, True),
    "99": ("error_handler", 2, False),
}
CONTAINER_WF_DIR = "/home/node/farewatch/workflows"  # ./n8n is mounted read-only here


def workflow_files() -> dict[str, pathlib.Path]:
    return {p.name[:2]: p for p in sorted(WF_DIR.glob("*.json"))} if WF_DIR.is_dir() else {}


def load(p: pathlib.Path) -> dict:
    return json.loads(p.read_text())


def installed_node_types() -> set[str]:
    p = sh(["docker", "compose", "exec", "-T", "n8n", "sh", "-c",
            "n8n export:nodes --output=/tmp/fw_nodes.json >/dev/null 2>&1 && cat /tmp/fw_nodes.json"], timeout=120)
    if p.returncode != 0:
        raise RuntimeError(f"n8n export:nodes failed: {p.stderr.strip()[-200:]}")
    return {n["name"] for n in json.loads(p.stdout)}


def db_workflows() -> dict[str, dict]:
    """name -> {id, active, settings} from the n8n database (read-only)."""
    with pg_connect("app", autocommit=True, dbname="n8n") as c, c.cursor() as cur:
        cur.execute("SELECT id, name, active, settings FROM workflow_entity")
        return {name: {"id": i, "active": a, "settings": s or {}} for i, name, a, s in cur.fetchall()}


@named("n8n.expected_workflows")
def expected_workflows():
    files = workflow_files()
    out = []
    for prefix, (role, phase, _) in EXPECTED.items():
        n = f"n8n.file.{prefix}_{role}"
        if prefix in files:
            out.append(PASS(n, f"ls n8n/workflows/{prefix}_*.json", files[prefix].name))
        else:
            out.append(SKIP(n, NOT_BUILT.format(phase), f"ls n8n/workflows/{prefix}_*.json"))
    extra = [p.name for k, p in files.items() if k not in EXPECTED]
    if extra:
        out.append(FAIL("n8n.file.unexpected", "ls n8n/workflows", f"not in docs/PLAN.md: {extra}"))
    return out


@named("n8n.json_wellformed")
def json_wellformed():
    files = workflow_files()
    if not files:
        return SKIP("n8n.json_wellformed", NOT_BUILT.format(2), "ls n8n/workflows/*.json")
    out = []
    for p in files.values():
        n = f"n8n.json.{p.stem}"
        try:
            wf = load(p)
        except json.JSONDecodeError as e:
            out.append(FAIL(n, f"json.load({p.name})", str(e)))
            continue
        missing = [k for k in ("name", "nodes", "connections") if k not in wf]
        names = [x.get("name") for x in wf.get("nodes", [])]
        dangling = [s for s in wf.get("connections", {}) if s not in names]
        ok = not missing and not dangling and bool(names)
        out.append(check(n, ok, f"json.load({p.name})",
                         f"name={wf.get('name')!r} nodes={len(names)}"
                         + (f" missing keys {missing}" if missing else "") + (f" connections from unknown nodes {dangling}" if dangling else "")))
    return out


@named("n8n.node_types")
def node_types():
    files = workflow_files()
    if not files:
        return SKIP("n8n.node_types", NOT_BUILT.format(2))
    installed = installed_node_types()
    out = []
    for p in files.values():
        used = sorted({x["type"] for x in load(p).get("nodes", [])})
        unknown = [t for t in used if t not in installed]
        out.append(check(f"n8n.node_types.{p.stem}", not unknown, "n8n export:nodes (running n8n)",
                         f"{len(used)} node types, unknown: {unknown or 'none'}"))
    return out


@named("n8n.import")
def import_cleanly():
    files = workflow_files()
    if not files:
        return SKIP("n8n.import", NOT_BUILT.format(2))
    out = []
    for p in files.values():
        # Throwaway sqlite in /tmp of a one-off container: the real n8n database is never touched.
        cmd = ["docker", "compose", "run", "--rm", "--no-deps", "-T",
               "-e", "DB_TYPE=sqlite", "-e", "N8N_USER_FOLDER=/tmp/fw_import",
               "n8n", "import:workflow", f"--input={CONTAINER_WF_DIR}/{p.name}"]
        r = sh(cmd, timeout=240)
        tail = (r.stdout + r.stderr).strip().splitlines()
        last = next((ln for ln in reversed(tail) if "import" in ln.lower() or "error" in ln.lower()), tail[-1] if tail else "")
        out.append(check(f"n8n.import.{p.stem}", r.returncode == 0 and "error" not in last.lower(),
                         f"docker compose run --rm n8n import:workflow --input=…/{p.name} (sqlite scratch)", last[:200]))
    return out


@named("n8n.active")
def active():
    files = workflow_files()
    if not files:
        return SKIP("n8n.active", NOT_BUILT.format(2))
    db = db_workflows()
    pub = published_ids()
    out = []
    for prefix, p in files.items():
        role, _, must_be_active = EXPECTED.get(prefix, (p.stem, 0, False))
        wf = load(p)
        name = wf.get("name")
        if pub and must_be_active and wf.get("id") not in pub:
            out.append(FAIL(f"n8n.active.{role}", "grep publish:workflow n8n/scripts/import.sh",
                            f"{name!r} ({wf.get('id')}) has a trigger but make seed never activates it"))
            continue
        n = f"n8n.active.{role}"
        row = db.get(name)
        if row is None:
            out.append(FAIL(n, "select name, active from n8n.workflow_entity", f"workflow {name!r} not loaded into n8n"))
        elif must_be_active:
            out.append(check(n, bool(row["active"]), "select name, active from n8n.workflow_entity", f"{name!r} active={row['active']}"))
        else:
            out.append(PASS(n, "select name from n8n.workflow_entity", f"{name!r} loaded (Error Trigger, activation not required)"))
    return out


@named("n8n.error_handler")
def error_handler():
    files = workflow_files()
    if "99" not in files:
        return SKIP("n8n.error_handler", NOT_BUILT.format(2))
    db = db_workflows()
    handler = db.get(load(files["99"]).get("name"))
    if handler is None:
        return FAIL("n8n.error_handler", "select id from n8n.workflow_entity", "error workflow not loaded into n8n")
    out = []
    for prefix, p in files.items():
        if prefix == "99":
            continue
        name = load(p).get("name")
        row = db.get(name)
        got = (row or {}).get("settings", {}).get("errorWorkflow")
        out.append(check(f"n8n.error_handler.{EXPECTED.get(prefix, (p.stem,))[0]}", got == handler["id"],
                         "select settings->>'errorWorkflow' from n8n.workflow_entity",
                         f"{name!r} errorWorkflow={got} (want {handler['id']})"))
    return out


@named("n8n.credentials")
def credentials():
    wanted = expected_credentials()
    if not wanted:
        return SKIP("n8n.credentials", NOT_BUILT.format(2), "n8n/scripts/render_credentials.js")
    with pg_connect("app", autocommit=True, dbname="n8n") as c, c.cursor() as cur:
        cur.execute("SELECT name, type FROM credentials_entity")  # never the data column
        have = set(cur.fetchall())
    return [check(f"n8n.credential.{n}", (n, ty) in have, "select name, type from n8n.credentials_entity",
                  f"{n!r} ({ty}) {'present' if (n, ty) in have else 'missing'}") for n, ty in wanted]


CHECKS = [expected_workflows, json_wellformed, node_types, import_cleanly, active, error_handler, credentials]
SUITE = Suite("validate-n8n", CHECKS)

if __name__ == "__main__":
    sys.exit(SUITE.main())
