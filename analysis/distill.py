#!/usr/bin/env python3
"""Second reduce: dedupe the 907 findings and surface the strongest distinctive
evidence per theme (for the architect's final synthesis)."""
import json, pathlib, re
from collections import defaultdict

b = json.loads(pathlib.Path("/mnt/projects/dev/invivo-console/analysis/intelligence_base.json").read_text())
CAP = {"WEDGE": 30, "S2": 30, "S1": 22, "S3": 22, "CTX": 14}

def norm(s): return re.sub(r"\W+", " ", (s or "").lower()).strip()[:70]

for theme in ["WEDGE", "S2", "S1", "S3", "CTX"]:
    items = b["themes"].get(theme, [])
    seen, uniq = set(), []
    for f in items:
        k = norm(f.get("quote","")) or norm(f.get("claim",""))
        if k in seen: continue
        seen.add(k); uniq.append(f)
    print("\n" + "="*94)
    print(f"{theme}  ({len(items)} raw -> {len(uniq)} unique; showing {min(len(uniq),CAP[theme])})")
    print("="*94)
    for f in uniq[:CAP[theme]]:
        q = " ".join((f.get("quote","") or "").split())
        print(f"\n • {f.get('claim','')}")
        print(f"   “{q[:180]}”")
        print(f"   — {f.get('source_title','')[:60]}")
