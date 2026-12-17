"""Static checks on the exported n8n workflows: they are what `make seed` imports.

Every node type and version below was checked against the n8n-io/n8n source (packages/nodes-base and
packages/@n8n/nodes-langchain) before use; a node outside this list fails the test.
"""
import json
from pathlib import Path

import pytest

WF_DIR = Path(__file__).resolve().parent.parent / "n8n" / "workflows"
ALLOWED = {
    "n8n-nodes-base.scheduleTrigger": {1.2}, "n8n-nodes-base.manualTrigger": {1},
    "n8n-nodes-base.postgres": {2.9}, "n8n-nodes-base.kafka": {2}, "n8n-nodes-base.kafkaTrigger": {2},
    "n8n-nodes-base.code": {2}, "n8n-nodes-base.if": {2.2}, "n8n-nodes-base.switch": {3.2},
    "n8n-nodes-base.httpRequest": {4.2}, "n8n-nodes-base.errorTrigger": {1}, "n8n-nodes-base.wait": {1.1},
    "n8n-nodes-base.executeWorkflow": {1.2}, "n8n-nodes-base.executeWorkflowTrigger": {1.1},
    "@n8n/n8n-nodes-langchain.agent": {3.1}, "@n8n/n8n-nodes-langchain.lmChatAnthropic": {1.6},
    "@n8n/n8n-nodes-langchain.lmChatGoogleGemini": {1.2},
}
FILES = sorted(WF_DIR.glob("*.json"))


def test_all_agent_workflows_exported():
    names = [f.name for f in FILES]
    for prefix in ("01_collector", "02_normalizer", "03_analyst", "04_advisor", "05_publisher", "99_error_handler"):
        assert any(n.startswith(prefix) for n in names), prefix


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_workflow_structure(path):
    wf = json.loads(path.read_text())
    ids = {json.loads(f.read_text())["id"] for f in FILES}
    names = {n["name"] for n in wf["nodes"]}
    assert len(names) == len(wf["nodes"]), "node names must be unique"
    for n in wf["nodes"]:
        assert n["type"] in ALLOWED, n["type"]
        assert n["typeVersion"] in ALLOWED[n["type"]], (n["name"], n["typeVersion"])
        if n["type"] == "n8n-nodes-base.executeWorkflow":
            assert n["parameters"]["workflowId"]["value"] in ids
    for src, outs in wf["connections"].items():
        assert src in names, src
        for links in outs.values():
            for group in links:
                for link in group:
                    assert link["node"] in names, link["node"]
    if wf["id"] != "FwErrorHandler01":
        assert wf["settings"].get("errorWorkflow") == "FwErrorHandler01"


def test_no_secret_values_in_workflows():
    text = "".join(f.read_text() for f in FILES).lower()
    for marker in ("api_key=", "sk-ant-", "bearer duffel_", "x-access-token\": \"", "aiza"):
        assert marker not in text, marker


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_no_paired_item_lookup_after_kafka(path):
    """The Kafka node returns one item per batch linked to every input: `.item` after it fails for batches > 1."""
    wf = json.loads(path.read_text())
    nodes = {n["name"]: n for n in wf["nodes"]}
    todo = [n["name"] for n in wf["nodes"] if n["type"] == "n8n-nodes-base.kafka"]
    seen = set()
    while todo:
        for group in wf["connections"].get(todo.pop(), {}).get("main", []):
            for link in group:
                if link["node"] not in seen:
                    seen.add(link["node"])
                    todo.append(link["node"])
    for name in seen:
        assert "').item." not in json.dumps(nodes[name]["parameters"]), name
