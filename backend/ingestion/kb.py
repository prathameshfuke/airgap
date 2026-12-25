"""Local hybrid knowledge base: sqlite-vec for meaning, BM25 for exact terms, fused by rank."""
from __future__ import annotations

import re
import sqlite3
import struct
from pathlib import Path

import sqlite_vec
from rank_bm25 import BM25Okapi

from backend import settings
from backend.agent.limits import START
from backend.ingestion.ocr import extract_pages
from backend.router.registry import LLMError, registry

HEADING = re.compile(rf"^\s*(\d{{1,2}}(?:\.\d{{1,2}}){{0,3}})[.)]?\s+(?={START}|(?<=\.\d )\d+ [a-z]{{2}}|(?<=\.\d\d )\d+ [a-z]{{2}})([^\n]{{3,}})$", re.M)
MAX_CHARS = 1400


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(settings.KB_DB, timeout=30)
    con.row_factory = sqlite3.Row
    con.enable_load_extension(True)
    sqlite_vec.load(con)
    con.enable_load_extension(False)
    con.execute("CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, file TEXT, title TEXT, page INT, section TEXT, text TEXT)")
    return con


def _has_vectors(con: sqlite3.Connection) -> bool:
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE name='vec'").fetchone())


def _pack(v: list[float]) -> bytes:
    return struct.pack(f"{len(v)}f", *v)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", text.lower())


def chunk_pages(pages: list[dict]) -> list[dict]:
    """Split on numbered headings so every chunk carries a citable section. A section that runs
    onto the next page keeps its number there."""
    chunks, section = [], "Preamble"
    for p in pages:
        text, pos, parts = p["text"], 0, []
        for m in HEADING.finditer(text):
            if "." not in m[1] and len(m[2]) > 91:
                continue  # a sentence that starts with a number. A clause such as 4.1 may be any length
            parts.append((section, text[pos:m.start()]))
            section, pos = f"{m[1]} {m[2].strip()}"[:90], m.start()
        parts.append((section, text[pos:]))
        for sec, body in parts:
            body = body.strip()
            while len(body) > 30:
                cut = len(body) if len(body) <= MAX_CHARS else max(body.rfind("\n", 200, MAX_CHARS), 0) or MAX_CHARS
                chunks.append({"page": p["page"], "section": sec, "text": body[:cut].strip()})
                body = body[cut:].strip()
    return chunks


def index(path: Path) -> dict:
    pages = extract_pages(path)
    chunks = chunk_pages(pages)
    if not chunks:
        raise ValueError(f"No readable text in {path.name}")
    title = next((ln.strip() for ln in pages[0]["text"].splitlines() if len(ln.strip()) > 8), path.stem)[:120]
    warning = None
    try:
        vectors = registry.embed([f"search_document: {title}\n{c['section']}\n{c['text']}" for c in chunks])
    except LLMError as e:
        vectors, warning = [], f"Keyword search only, embeddings failed: {e}"
    con = _db()
    with con:
        remove(path.name, con)
        if vectors:
            con.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS vec USING vec0(embedding float[{len(vectors[0])}] distance_metric=cosine)")
        for i, c in enumerate(chunks):
            rowid = con.execute("INSERT INTO chunks(file,title,page,section,text) VALUES(?,?,?,?,?)",
                                (path.name, title, c["page"], c["section"], c["text"])).lastrowid
            if vectors:
                con.execute("INSERT INTO vec(rowid, embedding) VALUES(?,?)", (rowid, _pack(vectors[i])))
    con.close()
    return {"file": path.name, "title": title, "chunks": len(chunks), "pages": len(pages), "warning": warning}


def remove(name: str, con: sqlite3.Connection | None = None) -> None:
    own = con is None
    con = con or _db()
    if _has_vectors(con):
        con.execute("DELETE FROM vec WHERE rowid IN (SELECT id FROM chunks WHERE file=?)", (name,))
    con.execute("DELETE FROM chunks WHERE file=?", (name,))
    if own:
        con.commit()
        con.close()


def documents() -> list[dict]:
    con = _db()
    vec = _has_vectors(con)
    embedded = "SUM(id IN (SELECT rowid FROM vec))" if vec else "0"
    rows = con.execute(f"SELECT file, title, COUNT(*) chunks, MAX(page) pages, {embedded} embedded FROM chunks GROUP BY file ORDER BY file")
    out = [dict(r) for r in rows]
    con.close()
    return out


def _cite(row: dict) -> str:
    return f"{row['file']}, p.{row['page']}, §{row['section']}"


def whole_document(file: str, limit: int = 9000) -> list[dict]:
    """Every passage of a short document, or nothing if it is long. A procedure's clauses qualify each other,
    so when one document clearly answers the question it is better read in full."""
    con = _db()
    rows = [dict(r) for r in con.execute("SELECT * FROM chunks WHERE file=? ORDER BY id", (file,))]
    con.close()
    if sum(len(r["text"]) for r in rows) > limit:
        return []
    return [{**r, "matched": ["same document"], "citation": _cite(r)} for r in rows]


def search(query: str, k: int = 5) -> list[dict]:
    con = _db()
    rows = {r["id"]: dict(r) for r in con.execute("SELECT * FROM chunks")}
    if not rows:
        con.close()
        return []
    scores: dict[int, float] = {}
    matched: dict[int, set[str]] = {}

    def fuse(ids: list[int], how: str) -> None:
        for rank, i in enumerate(ids):
            scores[i] = scores.get(i, 0) + 1 / (60 + rank)
            matched.setdefault(i, set()).add(how)

    # ponytail: BM25 index rebuilt per query, fine to a few thousand chunks. Move to SQLite FTS5 beyond that.
    ids = list(rows)
    corpus, asked = [_words(f"{rows[i]['title']} {rows[i]['section']} {rows[i]['text']}") for i in ids], _words(query)
    # Keep any passage that shares a word. In a small knowledge base BM25 scores can be zero or negative.
    ranked = sorted(zip(BM25Okapi(corpus).get_scores(asked), ids, corpus), key=lambda r: r[0], reverse=True)
    fuse([i for _, i, words in ranked if set(asked) & set(words)][:20], "keyword")
    if _has_vectors(con):
        try:
            q = _pack(registry.embed([f"search_query: {query}"])[0])
            fuse([r["rowid"] for r in con.execute(
                "SELECT rowid FROM vec WHERE embedding MATCH ? AND k = 20 ORDER BY distance", (q,))], "semantic")
        except LLMError:
            pass  # keyword results still stand, and `matched` shows which index answered
    con.close()
    best = sorted(scores, key=lambda i: -scores[i])[:k]
    return [{**rows[i], "score": round(scores[i], 4), "matched": sorted(matched[i]),
             "citation": _cite(rows[i])} for i in best]
