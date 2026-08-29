#!/usr/bin/env python3
"""Add invivo.realtimedata.ai -> localhost:8090 to the apostles CF tunnel + DNS.
Additive & idempotent: preserves existing ingress (apostles, cao), inserts invivo
before the catch-all, PUTs the full config back, and creates the proxied CNAME.
Credentials come from env (never printed)."""
import os, sys, json, urllib.request

ACC  = os.environ["CLOUDFLARE_ACCOUNT_ID"]
TOK  = os.environ["CLOUDFLARE_API_TOKEN"]
ZONE = "90811afaa28227d3b39bac04fdf5252e"
TUN  = "2861720e-ca64-4cb8-8d2e-c67d5e9a4c5b"
HOST = "invivo.realtimedata.ai"
SVC  = "http://localhost:8090"
API  = "https://api.cloudflare.com/client/v4"

def call(method, path, body=None):
    req = urllib.request.Request(API + path, method=method,
        headers={"Authorization": f"Bearer {TOK}", "Content-Type": "application/json"},
        data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)

# 1) tunnel configuration
cfg = call("GET", f"/accounts/{ACC}/cfd_tunnel/{TUN}/configurations")
if not cfg.get("success"):
    print("GET config failed:", cfg.get("errors")); sys.exit(1)
config = cfg["result"]["config"] or {}
ingress = config.get("ingress", [])

if any(r.get("hostname") == HOST for r in ingress):
    print(f"ingress already has {HOST} — skipping insert")
else:
    catch = ingress[-1] if ingress and "hostname" not in ingress[-1] else {"service": "http_status:404"}
    body = [r for r in ingress if "hostname" in r]
    body.append({"hostname": HOST, "service": SVC})
    body.append(catch)
    config["ingress"] = body
    put = call("PUT", f"/accounts/{ACC}/cfd_tunnel/{TUN}/configurations", {"config": config})
    if not put.get("success"):
        print("PUT config failed:", put.get("errors")); sys.exit(1)
    print(f"ingress updated: added {HOST} -> {SVC}")

# 2) DNS CNAME (proxied) -> tunnel
existing = call("GET", f"/zones/{ZONE}/dns_records?name={HOST}")
if existing.get("result"):
    print(f"DNS {HOST} already exists -> {existing['result'][0]['content']}")
else:
    rec = call("POST", f"/zones/{ZONE}/dns_records", {
        "type": "CNAME", "name": HOST, "content": f"{TUN}.cfargotunnel.com",
        "proxied": True, "ttl": 1})
    if not rec.get("success"):
        print("DNS create failed:", rec.get("errors")); sys.exit(1)
    print(f"DNS created: {HOST} -> {TUN}.cfargotunnel.com (proxied)")

print("done.")
