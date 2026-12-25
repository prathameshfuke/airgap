"""Run demo flows against the live server and report what happened. Usage: python -m scripts.run_demo [demo-id ...]

Exit code is 0 only if every flow completed with its checks passed and its files downloadable.
"""
from __future__ import annotations

import json
import sys
import time

import httpx

from backend import settings

BASE = f"http://127.0.0.1:{settings.PORT}/api"


def show(e: dict) -> None:
    t = e["type"]
    if t in ("delta", "ping", "step", "progress"):
        return
    if t == "routing_decision":
        text = f"{e['task_type']} -> {e['model']} | {e['reason']} | {e['latency_ms']} ms"
    elif t == "plan":
        text = " / ".join(e["steps"])
    elif t == "tool_call":
        args = e["args"] or {}
        text = f"{e['tool']} {args['code'] if 'code' in args else json.dumps(args)}"
    elif t == "observation":
        text = f"{'ok' if e['ok'] else 'FAILED'} {e['text'][:1500]}"
    elif t == "artifact":
        text = f"{e['name']} {e['size']} B sha256 {e['sha256'][:16]}"
    else:
        text = json.dumps({k: v for k, v in e.items() if k != "type"}, ensure_ascii=False)[:2500]
    print(f"[{time.strftime('%H:%M:%S')}] {t.upper()}: {text}", flush=True)


def run(client: httpx.Client, demo_id: str) -> bool:
    demo = client.post(f"{BASE}/demos/{demo_id}/load").raise_for_status().json()
    print(f"\n===== {demo['title']} =====", flush=True)
    done: dict = {}
    verified = False
    with client.stream("POST", f"{BASE}/chat", json={"prompt": demo["prompt"], "files": [demo["file"]] if demo["file"] else []}) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if line.startswith("data: "):
                e = json.loads(line[6:])
                show(e)
                done = e
                verified = e.get("verified", verified)
    ok = done.get("status") == "completed" and verified
    for a in done.get("artifacts", []):
        got = client.get(f"{BASE}/artifacts/{a['run_id']}/{a['name']}?download=true")
        preview = client.get(f"{BASE}/artifacts/{a['run_id']}/{a['name']}/preview")
        good = got.status_code == 200 and len(got.content) == a["size"] and preview.status_code == 200
        print(f"  download {a['name']}: {'ok' if good else 'FAILED'}")
        ok &= good
    return ok


def main() -> int:
    with httpx.Client(timeout=None, trust_env=False) as client:
        ids = sys.argv[1:] or [d["id"] for d in client.get(f"{BASE}/demos").json()]
        results = {i: run(client, i) for i in ids}
        test = client.post(f"{BASE}/audit/test-egress").json()
        results["air-gap test"] = test["passed"]
        print("\n===== Air-gap test =====\n" + json.dumps(test, indent=1))
        chain = client.get(f"{BASE}/audit/log?limit=1").json()["chain"]
        results["audit chain"] = chain["intact"]
    print("\n===== Summary =====")
    for name, ok in results.items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
