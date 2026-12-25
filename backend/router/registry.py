"""YAML model registry and the single OpenAI-compatible client all inference goes through."""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass

import httpx
import yaml

from backend import settings


class LLMError(RuntimeError):
    pass


@dataclass(frozen=True)
class Model:
    id: str
    capabilities: frozenset[str]
    context: int
    priority: int


@dataclass(frozen=True)
class Task:
    name: str
    requires: frozenset[str]
    driver: frozenset[str]  # capabilities of the model that runs the steps, when it differs from the reader
    description: str
    keywords: tuple[str, ...]


class Registry:
    def __init__(self, path=settings.MODELS_YAML, base_url: str = settings.BASE_URL):
        self.path, self.base_url = path, base_url
        # trust_env=False: never pick up a proxy from the environment.
        self._http = httpx.Client(timeout=httpx.Timeout(300, connect=15), trust_env=False)
        self._lock = threading.Lock()
        self._mtime = 0.0
        self._models: list[Model] = []
        self._tasks: dict[str, Task] = {}
        self._served: tuple[float, set[str] | None] = (0.0, None)
        self._tight = False  # learned: the chat models do not all fit on the GPU
        self.bytes_sent = 0

    # -- config ---------------------------------------------------------------
    def _load(self) -> None:
        with self._lock:
            mtime = self.path.stat().st_mtime
            if mtime == self._mtime:
                return
            raw = yaml.safe_load(self.path.read_text())
            self._models = [
                Model(m["id"], frozenset(m["capabilities"]), int(m.get("context", 8192)), int(m.get("priority", 0)))
                for m in raw["models"]
            ]
            self._tasks = {
                name: Task(name, frozenset(t["requires"]), frozenset(t.get("driver", t["requires"])), t["description"], tuple(t.get("keywords", ())))
                for name, t in raw["tasks"].items()
            }
            self._mtime = mtime

    @property
    def models(self) -> list[Model]:
        self._load()
        return self._models

    @property
    def tasks(self) -> dict[str, Task]:
        self._load()
        return self._tasks

    # -- availability ---------------------------------------------------------
    def served(self) -> set[str] | None:
        """Model ids on the inference server, or None if it cannot be reached. Cached for 15 s."""
        at, ids = self._served
        if time.monotonic() - at < 15 and at:
            return ids
        try:
            r = self._http.get(f"{self.base_url}/models", timeout=8)
            r.raise_for_status()
            ids = {m["id"].removesuffix(":latest") for m in r.json().get("data") or []}
        except (httpx.HTTPError, ValueError, KeyError):
            ids = None
        self._served = (time.monotonic(), ids)
        return ids

    def pick(self, requires: frozenset[str] | set[str]) -> Model:
        capable = sorted((m for m in self.models if requires <= m.capabilities), key=lambda m: -m.priority)
        if not capable:
            raise LLMError(f"No model in {self.path.name} has capabilities {sorted(requires)}")
        served = self.served()
        if served is None:
            raise LLMError(f"Inference server is not reachable at {self.base_url}")
        for m in capable:
            if m.id.removesuffix(":latest") in served:
                return m
        raise LLMError(f"None of {[m.id for m in capable]} is installed on the inference server. Run `ollama pull`.")

    # -- inference ------------------------------------------------------------
    def _make_room(self, model: Model) -> None:
        """Get `model` fully onto the GPU. When memory is short Ollama loads a model partly on the CPU, several times
        slower, and leaves it there, so unload the others and load it again. Servers without /api/ps are left alone.
        # ponytail: two users on different models will swap them in turn. Add GPU memory or a second server for that."""
        root = self.base_url.removesuffix("/v1")
        name = lambda m: m["name"].removesuffix(":latest")  # noqa: E731
        freed = False
        try:
            for _ in range(3):
                r = self._http.get(f"{root}/api/ps", timeout=8)
                if r.status_code != 200:
                    return
                loaded = r.json().get("models") or []
                me = next((m for m in loaded if name(m) == model.id.removesuffix(":latest")), None)
                if me and me["size_vram"] in (0, me["size"]):  # all on the GPU, or a machine without one
                    return
                others = [m for m in loaded if m is not me and m["size_vram"] > 1e9]
                self._tight |= bool(me and others)
                if me and not others and not freed:
                    return  # too big for this GPU on its own; nothing to gain
                for m in ([*others, me] if me else others) if self._tight else []:
                    self._http.post(f"{root}/api/generate", json={"model": m["name"], "keep_alive": 0}, timeout=30)
                    freed = True
                if freed:
                    time.sleep(4)  # the memory of an unloaded model comes back with a delay
                self._http.post(f"{root}/api/generate", json={"model": model.id}, timeout=90)
        except (httpx.HTTPError, ValueError, KeyError):
            pass  # only an optimisation: the request itself will report a real problem

    def chat(self, model: Model, messages: list[dict], *, max_tokens: int = 4096, temperature: float = 0.1,
             json_mode: bool = False) -> Iterator[str]:
        """Stream text. Always streams: Cloudflare drops requests with no response headers after 100 s."""
        body: dict = {"model": model.id, "messages": messages, "stream": True,
                      "max_tokens": max_tokens, "temperature": temperature}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = json.dumps(body).encode()
        self._make_room(model)
        for attempt in range(3):
            started = False
            try:
                self.bytes_sent += len(data)
                with self._http.stream("POST", f"{self.base_url}/chat/completions", content=data,
                                       headers={"Content-Type": "application/json"}) as r:
                    if r.status_code != 200:
                        detail = r.read().decode(errors="replace")[:300]
                        if r.status_code >= 500 and attempt < 2:
                            time.sleep(3 * (attempt + 1))
                            continue
                        raise LLMError(f"{model.id}: HTTP {r.status_code} {detail}")
                    for line in r.iter_lines():
                        if not line.startswith("data:") or line.endswith("[DONE]"):
                            continue
                        chunk = json.loads(line[5:])
                        if "error" in chunk:
                            raise LLMError(f"{model.id}: {chunk['error']}")
                        for choice in chunk.get("choices") or []:
                            text = (choice.get("delta") or {}).get("content")
                            if text:
                                started = True
                                yield text
                    return
            except httpx.HTTPError as e:
                if started or attempt == 2:
                    raise LLMError(f"{model.id}: connection failed ({e!r})") from e
                time.sleep(3 * (attempt + 1))

    def complete(self, model: Model, messages: list[dict], **kw) -> str:
        return "".join(self.chat(model, messages, **kw))

    def embed(self, texts: list[str]) -> list[list[float]]:
        model = self.pick({"embeddings"})
        out: list[list[float]] = []
        for i in range(0, len(texts), 32):
            body = json.dumps({"model": model.id, "input": texts[i:i + 32]}).encode()
            self.bytes_sent += len(body)
            try:
                r = self._http.post(f"{self.base_url}/embeddings", content=body,
                                    headers={"Content-Type": "application/json"})
                r.raise_for_status()
                out += [d["embedding"] for d in r.json()["data"]]
            except (httpx.HTTPError, KeyError, ValueError) as e:
                raise LLMError(f"Embedding failed: {e!r}") from e
        return out


registry = Registry()
