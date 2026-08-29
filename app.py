#!/usr/bin/env python3
"""InVivo Intelligence Console — grounded exploration of the InVivo research corpus.

Reads the Deathstar-Lakehouse `InVivo` LanceDB (videos + transcripts + report PDFs
+ AI-story), does semantic retrieval over transcript_chunks (Voyage voyage-3), and
answers questions grounded ONLY in the corpus via the local qwen3-30b LLM — a live
demo of the cite-or-stay-silent grounding layer itself.

Endpoints:
  GET  /                     dashboard
  GET  /api/overview         corpus stats + financials
  GET  /api/videos           list/search videos
  GET  /api/video/{id}       one video (metadata + transcript)
  GET  /api/reports          list reports
  GET  /api/report/{id}      one report (text)
  GET  /api/aistory          AI-story rows
  POST /api/search           semantic search over all chunks
  POST /api/chat             RAG streaming answer (grounded + cited)
"""
import os, json, pathlib, time
import lancedb, requests
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT   = pathlib.Path("/mnt/projects/Deathstar-Lakehouse")
LANCE  = ROOT / "lance" / "InVivo"
HERE   = pathlib.Path(__file__).parent
VOYAGE_KEY   = os.environ.get("VOYAGE_API_KEY", "")
VOYAGE_MODEL = "voyage-3"
LLM_URL      = os.environ.get("LLM_URL", "http://127.0.0.1:8000/v1/chat/completions")
LLM_MODEL    = os.environ.get("LLM_MODEL", "qwen3-30b")

# Verified headline financials (from ingested reports + research; FY ends 30 June)
FINANCIALS = {
    "revenue": {"FY24-25": "€11.4bn", "FY23-24": "€11.7bn", "FY22-23": "€12.4bn"},
    "ebitda":  {"FY24-25": "~€385m", "FY23-24": "€384.4m", "FY22-23": "€333m"},
    "net_debt":{"FY24-25": "n/d", "FY23-24": "€1.8bn"},
    "employees": "14,778", "cooperatives": "163", "countries": "37-38",
    "divisions": [
        {"name": "Agriculture", "rev": "€3.6bn", "note": "Bioline, Soufflet Agriculture (#1 EU grain collector)"},
        {"name": "International Grain Trade", "rev": "€3.1bn", "note": "Soufflet Négoce by InVivo — 11 Mt loaded"},
        {"name": "Agri-food", "rev": "€3.4bn", "note": "Soufflet Malt = world #1 maltster; Episens; Cordier wine"},
        {"name": "Retail (TERACT)", "rev": "€1.3bn", "note": "Jardiland, Gamm vert — buyout/delist Jan 2026"},
    ],
}

db = lancedb.connect(LANCE)

def T(name):
    return db.open_table(name)

def voyage(texts, input_type="query"):
    r = requests.post("https://api.voyageai.com/v1/embeddings",
        headers={"Authorization": f"Bearer {VOYAGE_KEY}", "content-type": "application/json"},
        json={"input": texts, "model": VOYAGE_MODEL, "input_type": input_type}, timeout=30)
    r.raise_for_status()
    return [d["embedding"] for d in r.json()["data"]]

def _resolvers():
    """Build ref -> (title, url, kind) lookup maps once per retrieval (cheap; tables are small)."""
    maps = {}
    try:
        rp = T("reports").to_pandas()
        maps["reports"] = {x.doc_id: (x.title, x.url, "report") for x in rp.itertuples()}
        ai = T("invivo_ai_story").to_pandas()
        maps["invivo_ai_story"] = {x.ai_id: (x.title, x.url, "ai_story") for x in ai.itertuples()}
        for tbl in ["youtube_videos", "invivo_digital_factory"]:
            v = T(tbl).to_pandas()
            maps[tbl] = {x.video_id: (x.title, x.url, "video") for x in v.itertuples()}
    except Exception:
        pass
    return maps

def retrieve(query, k=24, per_source_frac=0.5):
    """Semantic retrieval with SOURCE-BALANCING: over-fetch by relevance, then cap any single
    source_table at ~per_source_frac of the results so the big ESG PDFs can't crowd out video /
    web evidence. Backfill by relevance if caps leave us short."""
    qvec = voyage([query], "query")[0]
    cand = T("transcript_chunks").search(qvec).limit(max(k * 3, 48)).to_list()  # sorted by distance
    cap = max(4, int(k * per_source_frac))
    picked, counts, seen = [], {}, set()
    for r in cand:
        s = r.get("source_table", "")
        if counts.get(s, 0) >= cap:
            continue
        picked.append(r); counts[s] = counts.get(s, 0) + 1; seen.add(r.get("chunk_id"))
        if len(picked) >= k:
            break
    if len(picked) < k:  # caps left slots — fill with next-most-relevant regardless of source
        for r in cand:
            if r.get("chunk_id") in seen:
                continue
            picked.append(r); seen.add(r.get("chunk_id"))
            if len(picked) >= k:
                break
    maps = _resolvers()
    out = []
    for r in picked:
        st = r.get("source_table", ""); ref = r.get("ref", "")
        title, url, kind = maps.get(st, {}).get(ref, (ref, "", st))
        out.append({"text": r.get("text", ""), "source_table": st, "ref": ref,
                    "title": title, "url": url, "kind": kind,
                    "score": float(r.get("_distance", 0))})
    return out

app = FastAPI(title="InVivo Intelligence Console")

@app.get("/", response_class=HTMLResponse)
def index():
    return (HERE / "static" / "index.html").read_text()

@app.get("/api/overview")
def overview():
    def counts(t):
        df = T(t).to_pandas()
        s = {str(k): int(v) for k, v in df["status"].value_counts().items()} if "status" in df and len(df) else {}
        return len(df), s
    yv, ys = counts("youtube_videos")
    dv, ds = counts("invivo_digital_factory")
    rv, _  = counts("reports")
    av, _  = counts("invivo_ai_story")
    # total transcript hours (from durations of transcribed rows)
    def secs(t):
        df = T(t).to_pandas()
        if "duration_s" in df and "status" in df:
            m = df[df["status"].isin(["transcribed","embedded"])]
            return int(m["duration_s"].sum())
        return 0
    hours = round((secs("youtube_videos")+secs("invivo_digital_factory"))/3600, 1)
    return {
        "channels": [
            {"name": "Groupe InVivo (official)", "handle": "@GroupeInVivoOfficiel", "table": "youtube_videos", "videos": yv, "status": ys},
            {"name": "InVivo Digital Factory", "handle": "@InVivoDigitalFactory", "table": "invivo_digital_factory", "videos": dv, "status": ds},
        ],
        "reports": rv, "ai_story": av, "chunks": T("transcript_chunks").count_rows(),
        "transcribed_hours": hours, "financials": FINANCIALS,
    }

@app.get("/api/videos")
def videos(source: str = "", q: str = "", limit: int = 500):
    frames = []
    tables = {"groupe_invivo":"youtube_videos","digital_factory":"invivo_digital_factory"}
    for src, tbl in tables.items():
        if source and source != src: continue
        df = T(tbl).to_pandas()
        for r in df.itertuples():
            if q and q.lower() not in (str(r.title)+str(r.description)).lower(): continue
            frames.append({"video_id": r.video_id, "title": r.title, "source": r.source,
                "url": r.url, "upload_date": r.upload_date, "duration_s": int(r.duration_s or 0),
                "view_count": int(r.view_count or 0), "transcript_chars": int(r.transcript_chars or 0),
                "status": r.status})
    frames.sort(key=lambda x: x["upload_date"], reverse=True)
    return {"videos": frames[:limit], "total": len(frames)}

@app.get("/api/video/{vid}")
def video(vid: str):
    for tbl in ["youtube_videos","invivo_digital_factory"]:
        df = T(tbl).to_pandas(); row = df[df.video_id == vid]
        if len(row):
            r = row.iloc[0].to_dict()
            r.pop("embedding", None)
            return JSONResponse(json.loads(json.dumps(r, default=str)))
    return JSONResponse({"error":"not found"}, status_code=404)

@app.get("/api/reports")
def reports():
    df = T("reports").to_pandas()
    out = [{"doc_id": r.doc_id, "title": r.title, "category": r.category,
            "fiscal_year": r.fiscal_year, "url": r.url, "pages": int(r.pages or 0),
            "text_chars": int(r.text_chars or 0)} for r in df.itertuples()]
    out.sort(key=lambda x: (x["category"], x["fiscal_year"]))
    return {"reports": out}

@app.get("/api/report/{doc_id}")
def report(doc_id: str):
    df = T("reports").to_pandas(); row = df[df.doc_id == doc_id]
    if len(row):
        r = row.iloc[0].to_dict(); r.pop("embedding", None)
        return JSONResponse(json.loads(json.dumps(r, default=str)))
    return JSONResponse({"error":"not found"}, status_code=404)

@app.get("/api/aistory")
def aistory():
    df = T("invivo_ai_story").to_pandas()
    out = [{"ai_id": r.ai_id, "title": r.title, "source_kind": r.source_kind,
            "source": r.source, "url": r.url, "why_selected": r.why_selected,
            "text_chars": int(r.text_chars or 0)} for r in df.itertuples()]
    return {"ai_story": out}

@app.post("/api/search")
async def search(req: Request):
    body = await req.json()
    hits = retrieve(body.get("q",""), int(body.get("k", 24)))
    return {"hits": hits}

SYSTEM = """You are the InVivo Intelligence analyst for Bartholdi — a strategy consultant whose single job is to surface CONSULTING WEDGES: the specific, exploitable gap between what InVivo presents publicly and the data-foundation / grounding / provenance / governance / sovereignty capability they lack. You answer STRICTLY from the CONTEXT passages (their transcripts, financial/ESG reports, AI-story sources).

How to answer:
- LEAD WITH THE WEDGE. In the first one or two sentences, state the gap and the consulting opportunity plainly. Never open with a balanced summary of their strengths, and never bury the gap behind a "However".
- Then support it with grounded evidence, citing passages inline as [n]. Acknowledge their genuine strengths only briefly, and only to sharpen the gap.
- Be direct, specific and opportunity-oriented — this is wedge-finding for a pitch, not a neutral report.
- If the context does not contain the answer, say so plainly — never invent figures. This cite-or-stay-silent discipline is the product we are demonstrating.
- ALWAYS FINISH THE THOUGHT: close with the concrete use-case angle Bartholdi could propose to InVivo. Keep it tight; do not trail off.
- Answer in the user's language (French or English)."""

@app.post("/api/chat")
async def chat(req: Request):
    body = await req.json()
    messages = body.get("messages", [])
    user_msg = messages[-1]["content"] if messages else ""
    hits = retrieve(user_msg, int(body.get("k", 24)))
    ctx = "\n\n".join(f"[{i+1}] ({h['kind']}: {h['title']})\n{h['text']}" for i, h in enumerate(hits))
    llm_messages = [{"role":"system","content": SYSTEM}]
    for m in messages[:-1]:
        llm_messages.append({"role": m["role"], "content": m["content"]})
    llm_messages.append({"role":"user","content": f"CONTEXT:\n{ctx}\n\nQUESTION: {user_msg}"})

    def gen():
        # emit sources first as a JSON line
        yield "data: " + json.dumps({"type":"sources","sources":[
            {"n":i+1,"title":h["title"],"url":h["url"],"kind":h["kind"]} for i,h in enumerate(hits)]}) + "\n\n"
        try:
            with requests.post(LLM_URL, json={"model": LLM_MODEL, "messages": llm_messages,
                    "temperature": 0.2, "max_tokens": 1800, "stream": True},
                    stream=True, timeout=120) as r:
                if r.status_code != 200:
                    yield "data: " + json.dumps({"type":"error","error":f"LLM {r.status_code}. Is vLLM up on :8000?"}) + "\n\n"
                    return
                for line in r.iter_lines():
                    if not line: continue
                    s = line.decode("utf-8")
                    if s.startswith("data: "): s = s[6:]
                    if s.strip() == "[DONE]": break
                    try:
                        delta = json.loads(s)["choices"][0]["delta"].get("content","")
                        if delta: yield "data: " + json.dumps({"type":"token","token":delta}) + "\n\n"
                    except Exception: continue
        except Exception as e:
            yield "data: " + json.dumps({"type":"error","error":f"LLM unreachable: {e}"}) + "\n\n"
        yield "data: " + json.dumps({"type":"done"}) + "\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")

app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8090)))
