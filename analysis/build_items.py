#!/usr/bin/env python3
"""Assemble the full InVivo corpus into analysis windows (items.jsonl) for the
LangGraph analysis loop. One line per window: {idx, source, ref, title, url, text}.

- All 242 video transcripts (1 window each, capped at VIDEO_CAP chars).
- Report PDFs chunked at CHUNK chars, capped at REPORT_CAP chars/doc (logged — no
  silent truncation; the deep ESG tables are already covered by RAG).
- ai_story WEB items (videos are deduped against youtube tables).
"""
import json, pathlib
import lancedb

LANCE = pathlib.Path("/mnt/projects/Deathstar-Lakehouse/lance/InVivo")
OUT   = pathlib.Path("/mnt/projects/dev/invivo-console/analysis/items.jsonl")
OUT.parent.mkdir(parents=True, exist_ok=True)

VIDEO_CAP  = 8000
CHUNK      = 6000
REPORT_CAP = 60000   # cap per report doc; log the overflow

def clean(t): return " ".join((t or "").split())

def main():
    db = lancedb.connect(LANCE)
    items, capped = [], []
    # videos
    for tbl, src in [("youtube_videos","video"), ("invivo_digital_factory","df_video")]:
        for r in db.open_table(tbl).to_pandas().itertuples():
            t = clean(r.raw_transcript)
            if len(t) < 120:  # skip music-only / empty
                continue
            items.append({"source": src, "ref": r.video_id, "title": r.title,
                          "url": r.url, "text": t[:VIDEO_CAP]})
    # reports (chunked, capped/doc)
    for r in db.open_table("reports").to_pandas().itertuples():
        t = clean(r.raw_text)
        if len(t) > REPORT_CAP:
            capped.append((r.title, len(t), REPORT_CAP))
            t = t[:REPORT_CAP]
        for i in range(0, len(t), CHUNK):
            items.append({"source": "report", "ref": r.doc_id, "title": r.title,
                          "url": r.url, "text": t[i:i+CHUNK]})
    # ai_story WEB only (video ai_story dupes the video tables)
    for r in db.open_table("invivo_ai_story").to_pandas().itertuples():
        if r.source_kind != "web":
            continue
        t = clean(r.raw_text)
        for i in range(0, len(t), CHUNK):
            items.append({"source": "web", "ref": r.ai_id, "title": r.title,
                          "url": r.url, "text": t[i:i+CHUNK]})
    with OUT.open("w") as f:
        for i, it in enumerate(items):
            it["idx"] = i
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    print(f"wrote {len(items)} windows -> {OUT}")
    by = {}
    for it in items: by[it["source"]] = by.get(it["source"],0)+1
    print("by source:", by)
    if capped:
        print("CAPPED (logged, not silent):")
        for t,orig,cap in capped: print(f"  {t[:50]}: {orig:,} -> {cap:,} chars")

if __name__ == "__main__":
    main()
