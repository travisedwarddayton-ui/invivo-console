#!/usr/bin/env python3
"""LangGraph corpus-analysis loop (map-reduce over the full InVivo corpus).

Pattern the user asked for: load -> analyse -> save -> reload -> augment, one
window per round, resumable from an on-disk ledger (the source of truth). The
WORKER is the local qwen3-30b (architect/developer split: Claude synthesises the
final proposal from the distilled ledger; no Claude-API call inside a node).

Nodes:  load_batch -> analyze -> save -> (route) -> load_batch | reduce -> END
State persists to ledger.json every round, so a kill/restart continues where it
stopped. reduce() groups findings by theme into intelligence_base.json.
"""
import os, json, pathlib, time
from typing import TypedDict, List
import requests
from langgraph.graph import StateGraph, START, END

HERE   = pathlib.Path("/mnt/projects/dev/invivo-console/analysis")
ITEMS  = HERE / "items.jsonl"
LEDGER = HERE / "ledger.json"
BASE   = HERE / "intelligence_base.json"
LOG    = HERE / "graph.log"
LLM    = "http://127.0.0.1:8000/v1/chat/completions"
MODEL  = "qwen3-30b"

def log(m):
    line = f"[{time.strftime('%H:%M:%S')}] {m}"
    print(line, flush=True)
    with LOG.open("a") as f: f.write(line + "\n")

ITEM_LINES = ITEMS.read_text().splitlines()
TOTAL = len(ITEM_LINES)

class State(TypedDict):
    cursor: int
    round: int
    findings: List[dict]
    batch: List[dict]

SYS = (
"You are a consulting analyst for Bartholdi building a GROUNDED intelligence base on "
"InVivo Group for an AI-grounding / semantic-layer sales proposal. From the single passage "
"(InVivo's own video transcript or report), extract ONLY findings SUPPORTED by the text, "
"each tagged with one theme:\n"
"  S1  = specific AI point-solutions / agents (e.g. Maite/MALTimize malt AI, aladin.farm, Farmi, chatbots)\n"
"  S2  = data foundation / governance / provenance / semantic-layer / data-quality gaps or needs\n"
"  S3  = sovereignty, Microsoft/Azure/cloud, data ownership, external commercialisation/monetisation\n"
"  CTX = strategy, ambition, scale mandates, financials, org (Digital Factory, leaders)\n"
"  WEDGE = admissions of weakness: hallucination, manual/unreliable data, missing foundation, silos\n"
"Return STRICT JSON: {\"findings\":[{\"theme\":\"S1|S2|S3|CTX|WEDGE\",\"claim\":\"<=22 words\","
"\"quote\":\"verbatim <=35 words from the passage\"}]}. If nothing relevant, {\"findings\":[]}. "
"Do not invent; quotes must be copied from the passage."
)

def call_llm(passage_title, passage_text):
    body = {"model": MODEL, "temperature": 0.1, "max_tokens": 700,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": SYS},
                         {"role": "user", "content": f"PASSAGE (source: {passage_title}):\n{passage_text}"}]}
    for attempt in range(3):
        try:
            r = requests.post(LLM, json=body, timeout=90)
            if r.status_code == 200:
                content = r.json()["choices"][0]["message"]["content"]
                content = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
                return json.loads(content).get("findings", [])
        except Exception as e:
            log(f"    llm retry {attempt}: {e}")
        time.sleep(1)
    return []

# ── nodes ────────────────────────────────────────────────────────────────────
def load_batch(state: State):
    c = state["cursor"]
    batch = [json.loads(ITEM_LINES[c])] if c < TOTAL else []
    return {"batch": batch}

def analyze(state: State):
    batch = state["batch"]
    new = []
    for it in batch:
        found = call_llm(it["title"], it["text"])
        for f in found:
            if not isinstance(f, dict) or "theme" not in f: continue
            f["source_title"] = it["title"]; f["url"] = it["url"]
            f["source"] = it["source"]; f["ref"] = it["ref"]
            new.append(f)
    r = state["round"] + 1
    log(f"round {r}/{TOTAL} [{batch[0]['source'] if batch else '-'}] +{len(new)} findings "
        f"(total {len(state['findings'])+len(new)}) :: {batch[0]['title'][:48] if batch else ''}")
    return {"findings": state["findings"] + new, "cursor": state["cursor"] + 1, "round": r}

def save(state: State):
    LEDGER.write_text(json.dumps(
        {"cursor": state["cursor"], "round": state["round"], "findings": state["findings"]},
        ensure_ascii=False))
    return {}

def route(state: State):
    return "reduce" if state["cursor"] >= TOTAL else "load_batch"

def reduce(state: State):
    themes = {}
    for f in state["findings"]:
        themes.setdefault(f.get("theme", "?"), []).append(f)
    base = {"total_windows": TOTAL, "total_findings": len(state["findings"]),
            "by_theme": {k: len(v) for k, v in themes.items()}, "themes": themes}
    BASE.write_text(json.dumps(base, ensure_ascii=False, indent=1))
    log(f"REDUCE done: {len(state['findings'])} findings across {len(themes)} themes -> {BASE.name}")
    log(f"  by theme: {base['by_theme']}")
    return {}

# ── graph ────────────────────────────────────────────────────────────────────
def build():
    g = StateGraph(State)
    g.add_node("load_batch", load_batch)
    g.add_node("analyze", analyze)
    g.add_node("save", save)
    g.add_node("reduce", reduce)
    g.add_edge(START, "load_batch")
    g.add_edge("load_batch", "analyze")
    g.add_edge("analyze", "save")
    g.add_conditional_edges("save", route, {"load_batch": "load_batch", "reduce": "reduce"})
    g.add_edge("reduce", END)
    return g.compile()

def main():
    # resume from ledger
    if LEDGER.exists():
        led = json.loads(LEDGER.read_text())
        init = {"cursor": led["cursor"], "round": led["round"], "findings": led["findings"], "batch": []}
        log(f"RESUME from ledger: cursor={led['cursor']}/{TOTAL}, {len(led['findings'])} findings")
    else:
        init = {"cursor": 0, "round": 0, "findings": [], "batch": []}
        log(f"START fresh: {TOTAL} windows")
    app = build()
    app.invoke(init, config={"recursion_limit": TOTAL * 5 + 50})

if __name__ == "__main__":
    main()
