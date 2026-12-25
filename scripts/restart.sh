#!/usr/bin/env bash
# Restart the workbench server started by this script. Log: /tmp/workbench.log
cd "$(dirname "$0")/.."
[ -f /tmp/workbench.pid ] && kill "$(cat /tmp/workbench.pid)" 2>/dev/null && sleep 2
nohup .venv/bin/python -m backend.main > /tmp/workbench.log 2>&1 &
echo $! > /tmp/workbench.pid
for _ in $(seq 40); do curl -s http://127.0.0.1:8000/api/status >/dev/null && break; sleep 1; done
curl -s http://127.0.0.1:8000/api/status | head -c 1500; echo
