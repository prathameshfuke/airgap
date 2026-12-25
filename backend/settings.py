"""Paths and environment. Import this before anything that might phone home."""
import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
for key in ("DO_NOT_TRACK", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
    os.environ[key] = "1"

DATA = Path(os.environ.get("DATA_DIR", ROOT / "data")).resolve()
UPLOADS = DATA / "uploads"
ARTIFACTS = DATA / "artifacts"
KB_FILES = DATA / "kb_files"
KB_DB = DATA / "kb.db"
AUDIT_DB = DATA / "audit.db"
AUDIT_KEY = DATA / ".audit_key"
DEMO = ROOT / "demo_data"
MODELS_YAML = ROOT / "config" / "models.yaml"
WORKSPACE = yaml.safe_load((ROOT / "config" / "workspace.yaml").read_text())  # role, organisation, short_name
for d in (UPLOADS, ARTIFACTS, KB_FILES):
    d.mkdir(parents=True, exist_ok=True)

BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/")
SANDBOX_MODE = os.environ.get("SANDBOX_MODE", "auto")
SANDBOX_TIMEOUT = int(os.environ.get("SANDBOX_TIMEOUT", "90"))
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
