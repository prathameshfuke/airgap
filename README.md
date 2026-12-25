<img src="frontend/public/logo.svg" width="72" alt="">

# Airgap

A self-hosted agentic AI workbench for confidential refinery work. It runs open-weight models on your own server, reads scans and drawings, checks them against internal SOPs, and produces Word, Excel, PowerPoint and Python files.

## Run it

```bash
bash scripts/setup_studio.sh                 # installs into .venv, builds the UI, runs the tests (needs internet once)
bash scripts/start_ollama.sh qwen2.5:14b qwen2.5-coder:14b qwen2.5vl:7b nomic-embed-text
.venv/bin/python -m scripts.seed_demo_data   # synthetic SOPs, scanned report, P&ID
.venv/bin/python -m backend.main             # http://127.0.0.1:8000
```

Without a GPU, pull `qwen2.5:3b qwen2.5-coder:3b qwen2.5vl:3b nomic-embed-text` instead. The router uses whatever is installed.

**Everything on one GPU machine:** `bash scripts/one_box.sh` installs the models and the app together and starts them. No prompt leaves the box.

**Remote GPU for development:** run `notebooks/kaggle_ollama_server.ipynb` on Kaggle (GPU T4 x2, Internet on), then put the URL it
prints in `.env` as `OLLAMA_BASE_URL` and restart. The top bar turns amber in this mode because prompts leave the machine.

**Air-gap demo:** set `OLLAMA_BASE_URL=http://127.0.0.1:11434/v1`, restart, and press **Verify air-gap**.

## How it works

![Everything runs inside your own server, and the sandbox has no network](docs/architecture.svg)

| Part | Where | What it does |
|---|---|---|
| Router | `config/models.yaml`, `backend/router/` | Attachments first, then intent. Picks the highest-priority installed model with the needed capabilities. New model = new YAML entry, no restart. |
| Agent | `backend/agent/loop.py` | Plan, act, observe, verify, correct. Files are opened and checked by code before a run counts as completed. |
| Limit checks | `backend/agent/limits.py` | The model finds limits and readings. Code confirms each number is printed in the source, then does every comparison and fills the findings table. A calculation must reproduce the design guide's check case. |
| Reading | `backend/ingestion/ocr.py` | Text layer, else deskewed OCR. P&IDs are tiled at full resolution, and tags are cross-checked between OCR and the vision model. |
| Knowledge base | `backend/ingestion/kb.py` | sqlite-vec plus BM25, fused by rank, cited by file, page and section. |
| Sandbox | `backend/sandbox/` | See below. |
| Audit | `backend/audit/` | HMAC-chained log, socket monitor, egress guard and live egress test. |

## What the air-gap claims rest on

- **Sandbox.** `SANDBOX_MODE=auto` uses a Linux network namespace with no interfaces, a read-only view of the project, hidden
  secrets, and no capabilities. If namespaces are unavailable it falls back to a seccomp filter that denies `socket()`.
  The air-gap dialog names the isolation actually in use. `SANDBOX_MODE=docker` uses `docker run --network=none`.
- **OCR.** Runs in its own process behind the same seccomp filter, because native libraries can open connections that a
  Python guard cannot see. In testing the socket monitor caught exactly that during OCR.
- **Server process.** An audit hook refuses connections to anything except internal addresses and the configured model host.
- **Green status** needs all three: models on an internal address, no outside socket seen since start, and a passed egress test.

Known limits: the audit log detects edits, but detecting entries cut from the end needs the head hash noted elsewhere. There is no
user login, so keep it on `127.0.0.1` or behind your own SSO proxy. The host's own firewall is still the outer boundary.

Limit checks cover numeric limits, dates and yes/no defects that the model finds in the retrieved SOP text. A limit it does not find is
not checked, so the comparison table in each run shows exactly what was.

Demo SOPs, report and drawing are invented. Approval notes are drafts for a competent person to review and sign.
