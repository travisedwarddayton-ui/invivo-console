#!/usr/bin/env python3
"""Grounded-proposal evidence pass: run themed queries against the InVivo vector
corpus (same balanced retrieval as the console) and dump top chunks + sources so
the 3-solution proposal can cite InVivo's OWN material."""
import os, pathlib, textwrap
import lancedb, requests

LANCE = pathlib.Path("/mnt/projects/Deathstar-Lakehouse/lance/InVivo")
VK = os.environ["VOYAGE_API_KEY"]
db = lancedb.connect(LANCE)

def T(n): return db.open_table(n)

def voyage(q):
    r = requests.post("https://api.voyageai.com/v1/embeddings",
        headers={"Authorization": f"Bearer {VK}", "content-type": "application/json"},
        json={"input": [q], "model": "voyage-3", "input_type": "query"}, timeout=30)
    return r.json()["data"][0]["embedding"]

def resolvers():
    m = {}
    rp = T("reports").to_pandas(); m["reports"] = {x.doc_id:(x.title,x.url) for x in rp.itertuples()}
    ai = T("invivo_ai_story").to_pandas(); m["invivo_ai_story"] = {x.ai_id:(x.title,x.url) for x in ai.itertuples()}
    for t in ["youtube_videos","invivo_digital_factory"]:
        v = T(t).to_pandas(); m[t] = {x.video_id:(x.title,x.url) for x in v.itertuples()}
    return m

def retrieve(query, k=6, cap=3):
    cand = T("transcript_chunks").search(voyage(query)).limit(k*4).to_list()
    picked, cnt, seen = [], {}, set()
    for r in cand:
        s = r.get("source_table","")
        if cnt.get(s,0) >= cap: continue
        picked.append(r); cnt[s]=cnt.get(s,0)+1; seen.add(r.get("chunk_id"))
        if len(picked) >= k: break
    return picked

M = resolvers()
THEMES = [
    ("S1 · Maïté/MALTimize malt AI", "Maïté intelligence artificielle malt Soufflet optimisation production capteurs énergie"),
    ("S1 · GenAI use-case portfolio", "cas d'usage intelligence artificielle générative déploiement InVivo IA"),
    ("S2 · data quality / foundation", "qualité des données fondation data gouvernance donnée stratégie"),
    ("S2 · ESG carbon provenance", "empreinte carbone méthodologie données extrapolation vérification audit tierce partie"),
    ("S2 · Digital Factory / scale", "Digital Factory transformation digitale équipe data industrialiser"),
    ("S3 · sovereignty / cloud", "souveraineté données agriculteurs coopératives cloud Microsoft confiance"),
    ("S3 · commercialize externally", "commercialiser plateforme numérique service monétiser client externe"),
    ("Context · 2030 strategy digitize", "stratégie 2030 digitalisation transformation numérique ambition scaler IA"),
]

for label, q in THEMES:
    print("\n" + "="*90); print(label, "  <=", q); print("="*90)
    for r in retrieve(q):
        st = r.get("source_table",""); ref = r.get("ref","")
        title, url = M.get(st, {}).get(ref, (ref, ""))
        kind = {"reports":"REPORT","invivo_ai_story":"AI-STORY","youtube_videos":"VIDEO","invivo_digital_factory":"DF-VIDEO"}.get(st, st)
        snip = " ".join((r.get("text","") or "").split())[:280]
        print(f"\n [{kind}] {title[:70]}\n   {url}\n   \"{snip}\"")
