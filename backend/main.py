"""FastAPI app: SSE agent runs, files, knowledge base, audit, and the built UI, all on one port."""
from __future__ import annotations

import json
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from backend import settings  # first: sets offline environment variables

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.agent import artifacts
from backend.agent.loop import Agent
from backend.agent.tools import safe_child
from backend.audit import logger, network_monitor
from backend.ingestion import kb
from backend.ingestion.ocr import IMAGES, file_kind
from backend.router.registry import registry
from backend.sandbox.runner import get_runner

MAX_UPLOAD = 50 << 20
UPLOAD_TYPES = IMAGES | {".pdf", ".docx", ".xlsx", ".csv", ".txt", ".md"}
KB_TYPES = {".pdf", ".docx", ".txt", ".md"}

DEMOS = [
    {"id": "approval-note", "title": "Approval note from a scanned inspection report", "file": "PV-104_Inspection_Report_scan.pdf",
     "prompt": "Extract all critical findings, cross-check against our Pressure Vessel Maintenance SOP in the local KB, and draft a "
               "formal MRPL-style Approval Note as a Word document named Approval_Note_PV104.docx."},
    {"id": "pressure-drop", "title": "Pressure drop calculation with live Excel formulas", "file": None,
     "prompt": "Calculate the Darcy-Weisbach pressure drop for crude oil flow in a 12-inch schedule-40 carbon steel pipeline across "
               "flow rates from 100 to 500 m³/hr, plot the curve as pressure_drop_curve.png, and export a verified Excel calculation "
               "sheet with live formulas as Darcy_Weisbach_Calc.xlsx."},
    {"id": "pid", "title": "Read a P&ID and list its components", "file": "PID_Crude_Charge_Unit.png",
     "prompt": "Identify the main valves, pumps, and instrumentation tags in this drawing and summarize the process flow. "
               "Give me the component list as CSV."},
    {"id": "board-brief", "title": "Board brief from the inspection report", "file": "PV-104_Inspection_Report_scan.pdf",
     "prompt": "Check this inspection report against our Pressure Vessel Maintenance SOP and prepare a board brief as a PowerPoint "
               "presentation named Board_Brief_PV104.pptx: what was found, the risk, and the decisions needed before restart."},
]


@asynccontextmanager
async def lifespan(_: FastAPI):
    logger.record("server_start", {"inference": settings.BASE_URL, "sandbox": get_runner().isolation})
    network_monitor.install_guard()
    network_monitor.start_monitor()
    yield


app = FastAPI(title="Sovereign Workbench", lifespan=lifespan, docs_url=None, redoc_url=None)  # Swagger UI loads from a CDN


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20_000)


class ChatRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=20_000)
    files: list[str] = Field(default_factory=list, max_length=10)
    history: list[Turn] = Field(default_factory=list, max_length=20)


def _existing(folder: Path, name: str) -> Path:
    try:
        path = safe_child(folder, name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not path.is_file():
        raise HTTPException(404, f"{name} not found")
    return path


def _save(upload: UploadFile, folder: Path, types: set[str]) -> Path:
    name = Path(upload.filename or "").name
    if Path(name).suffix.lower() not in types:
        raise HTTPException(415, f"Unsupported file type. Use one of: {', '.join(sorted(types))}")
    try:
        path = safe_child(folder, name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    size = 0
    tmp = path.with_name(f".{path.name}.part")
    with tmp.open("wb") as f:
        while chunk := upload.file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD:
                break
            f.write(chunk)
    if size > MAX_UPLOAD:
        tmp.unlink()
        raise HTTPException(413, "File is larger than 50 MB")
    tmp.replace(path)
    return path


def _file_info(path: Path) -> dict:
    try:
        kind = file_kind(path)
    except Exception:  # unreadable upload: still list it so it can be removed
        kind = "unreadable"
    return {"name": path.name, "size": path.stat().st_size, "kind": kind}


@app.post("/api/chat")
def chat(req: ChatRequest) -> StreamingResponse:
    agent = Agent(req.prompt, [_existing(settings.UPLOADS, n) for n in req.files], [t.model_dump() for t in req.history])
    return StreamingResponse((f"data: {json.dumps(e, ensure_ascii=False, default=str)}\n\n" for e in agent.run()),
                             media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/runs")
def runs(limit: int = 5) -> list[list[dict]]:
    """Finished runs from the audit log, so a page reload does not lose work."""
    return logger.finished_runs(max(1, min(limit, 20)))


@app.get("/api/status")
def status() -> dict:
    served = registry.served()
    return {"endpoint": settings.BASE_URL, "reachable": served is not None, "sandbox": get_runner().isolation,
            "models": [{"id": m.id, "capabilities": sorted(m.capabilities), "installed": bool(served and m.id.removesuffix(":latest") in served)}
                       for m in registry.models],
            "network": network_monitor.status()}


@app.get("/api/files")
def list_files() -> list[dict]:
    return [_file_info(p) for p in sorted(settings.UPLOADS.iterdir()) if p.is_file() and not p.name.startswith(".")]


@app.post("/api/files")
def upload_file(file: UploadFile) -> dict:
    path = _save(file, settings.UPLOADS, UPLOAD_TYPES)
    logger.record("upload", {"file": path.name, "sha256": logger.sha256(path)})
    return _file_info(path)


@app.delete("/api/files/{name}")
def delete_file(name: str) -> dict:
    _existing(settings.UPLOADS, name).unlink()
    logger.record("delete_upload", {"file": name})
    return {"ok": True}


@app.get("/api/demos")
def demos() -> list[dict]:
    return [d | {"ready": not d["file"] or (settings.DEMO / d["file"]).is_file()} for d in DEMOS]


@app.post("/api/demos/{demo_id}/load")
def load_demo(demo_id: str) -> dict:
    demo = next((d for d in DEMOS if d["id"] == demo_id), None)
    if not demo:
        raise HTTPException(404, "No such demo")
    if demo["file"]:
        source = settings.DEMO / demo["file"]
        if not source.is_file():
            raise HTTPException(409, "Demo files are missing. Run: python -m scripts.seed_demo_data")
        shutil.copy(source, settings.UPLOADS / demo["file"])
    return demo


@app.get("/api/kb")
def kb_list() -> list[dict]:
    return kb.documents()


@app.post("/api/kb")
def kb_add(file: UploadFile) -> dict:
    path = _save(file, settings.KB_FILES, KB_TYPES)
    try:
        info = kb.index(path)
    except Exception as e:  # parser errors vary by format; the user needs the reason either way
        path.unlink(missing_ok=True)
        raise HTTPException(422, f"Could not index {path.name}: {e}") from e
    logger.record("kb_index", info | {"sha256": logger.sha256(path)})
    return info


@app.delete("/api/kb/{name}")
def kb_delete(name: str) -> dict:
    kb.remove(name)
    safe_child(settings.KB_FILES, name).unlink(missing_ok=True)
    logger.record("kb_remove", {"file": name})
    return {"ok": True}


@app.get("/api/kb/{name}/file")
def kb_file(name: str) -> FileResponse:
    return FileResponse(_existing(settings.KB_FILES, name), content_disposition_type="inline")


def _artifact(run_id: str, name: str) -> Path:
    folder = settings.ARTIFACTS / run_id
    if folder.resolve().parent != settings.ARTIFACTS or run_id.startswith("."):
        raise HTTPException(400, "Invalid run id")
    return _existing(folder, name)


@app.get("/api/artifacts/{run_id}/{name}")
def artifact(run_id: str, name: str, download: bool = False) -> FileResponse:
    path = _artifact(run_id, name)
    return FileResponse(path, filename=path.name, content_disposition_type="attachment" if download else "inline")


@app.get("/api/artifacts/{run_id}/{name}/preview")
def artifact_preview(run_id: str, name: str) -> dict:
    path = _artifact(run_id, name)
    try:
        return artifacts.preview(path)
    except Exception as e:
        raise HTTPException(422, f"Cannot preview {name}: {e}") from e


@app.api_route("/api/audit/test-egress", methods=["GET", "POST"])
def test_egress() -> dict:
    return network_monitor.test_egress()


@app.get("/api/audit/log")
def audit_log(limit: int = 200) -> dict:
    return {"chain": logger.verify(), "entries": logger.tail(max(1, min(limit, 1000)))}


dist = settings.ROOT / "frontend" / "dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=dist, html=True), name="ui")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.HOST, port=settings.PORT, log_level="info")
