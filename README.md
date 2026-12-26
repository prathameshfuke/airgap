![Airgap. AI for confidential engineering work, on a server you own.](docs/cover.webp)

Airgap reads scanned reports and drawings, checks them against your own procedures, and hands back Word, Excel, PowerPoint and Python files. It runs open-weight models on your server, so nothing has to go to a cloud service.

It comes set up for engineering work in a refinery. The same private AI [can be set up for other work](#use-it-for-other-work).

[![Fifty-six seconds of Airgap: what it is, then a real run. It reads a scanned report, compares every reading with its limit, and writes the approval note](docs/film.webp)](video/airgap.mp4)

**[Watch the film with sound](video/airgap.mp4)** (56 seconds)

## What it does

Ask for an approval note on a pressure vessel. Airgap reads the scanned inspection report, finds the limits in your SOPs, and compares every reading with its limit.

![Wall thickness at eight points of the demo vessel. CML-07 is at 10.4 mm, below the 10.8 mm minimum. CML-06 is at 11.4 mm, within 1 mm of it.](docs/thickness.webp)

The finished run shows what must happen before restart, what can be scheduled, and the Word note beside it.

![A finished run in Airgap. The answer lists the work needed before restart with its SOP clauses, and the approval note is open on the right.](docs/run.webp)

Drawings become a parts list, with each tag read twice: once by OCR and once by the vision model.

![A plant drawing next to the parts list read from it, with 24 tags.](docs/drawing.webp)

Calculations become a spreadsheet with live formulas, checked against the worked example in your own design guide.

![The pressure drop sheet. Inputs at the top, results as live formulas below, and a column that flags velocities under the limit.](docs/sheet.webp)

It works on a phone too.

<img src="docs/phone.webp" width="720" alt="Airgap on a phone: the start screen, a finished run, and the readings outside their limits.">

## Why you can trust a number

Language models are good at reading and poor at arithmetic, so Airgap splits the work.

![A reading goes from the scan, to the model that names it, to code that checks it is printed in the source, to code that compares it with the limit.](docs/check.webp)

## How it works

![A request goes to a router, which picks a model, then to an agent that reads, searches, compares, runs code and writes files. All of it is inside one server, and the audit log records every step.](docs/architecture.webp)

| Part | Where | What it does |
|---|---|---|
| Router | `config/models.yaml`, `backend/router/` | Attachments first, then intent. Picks the highest-priority installed model with the needed capabilities. New model = new YAML entry, no restart. |
| Agent | `backend/agent/loop.py` | Plan, act, observe, verify, correct. Files are opened and checked by code before a run counts as completed. |
| Limit checks | `backend/agent/limits.py` | The model finds limits and readings. Code confirms each number is printed in the source, then does every comparison and fills the findings table. A calculation must reproduce the design guide's check case. |
| Reading | `backend/ingestion/ocr.py` | Text layer, else deskewed OCR. P&IDs are tiled at full resolution, and tags are cross-checked between OCR and the vision model. |
| Knowledge base | `backend/ingestion/kb.py` | sqlite-vec plus BM25, fused by rank, cited by file, page and section. |
| Sandbox | `backend/sandbox/` | See below. |
| Audit | `backend/audit/` | HMAC-chained log, socket monitor, egress guard and live egress test. |

## Why nothing leaks

![Agent code runs inside a separate network with nothing connected, with the project read-only, no privileges, and time and memory limits. TCP, HTTPS and UDP attempts are all blocked.](docs/sandbox.webp)

- **Sandbox.** `SANDBOX_MODE=auto` uses a Linux network namespace with no interfaces, a read-only view of the project, hidden
  secrets, and no capabilities. If namespaces are unavailable it falls back to a seccomp filter that denies `socket()`.
  The air-gap dialog names the isolation actually in use. `SANDBOX_MODE=docker` uses `docker run --network=none`.
- **OCR.** Runs in its own process behind the same seccomp filter, because native libraries can open connections that a
  Python guard cannot see. In testing the socket monitor caught exactly that during OCR.
- **Server process.** An audit hook refuses connections to anything except internal addresses and the configured model host.
- **Green status** needs all three: models on an internal address, no outside socket seen since start, and a passed egress test.

![Three audit entries. The second was edited, so its signature is wrong and the link to the third is broken.](docs/audit.webp)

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

## Use it for other work

Reading, search with citations, limit checks, the sandbox and the audit log do not depend on the field. To set up a copy for a hospital, a law firm, a bank or your own team:

1. **Add your documents** in the app: PDF, Word, text or Markdown. Limits are read from numbered clauses such as `3.1`.
2. **Set the role and the organisation** in `config/workspace.yaml`.
3. **Adjust the task keywords** in `config/models.yaml` if your requests use other words.

Only the refinery setup has been tested from start to finish. The Word note keeps its approval layout, and the drawing reader knows P&IDs, so another layout or type of drawing needs code.

## Known limits

- **Audit log.** It detects edits, but detecting entries cut from the end needs the head hash noted elsewhere.
- **Login.** There is none, so keep it on `127.0.0.1` or behind your own SSO proxy. The host's own firewall is still the outer boundary.
- **Limit checks.** They cover numeric limits, dates and yes/no defects that the model finds in the retrieved SOP text. A limit it does not find is not checked, so the comparison table in each run shows exactly what was.
- **Runs vary.** The models do not write the same thing twice, and a run can fail. Its checks then mark it **Not completed** or **Has open points**. Run it again, or settle the points yourself.
- **Drafts.** Approval notes are drafts for a competent person to review and sign.

The demo company, SOPs, report and drawing are invented.
