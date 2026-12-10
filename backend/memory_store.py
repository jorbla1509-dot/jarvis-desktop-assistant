from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import BASE_DIR

DB_PATH = BASE_DIR / "memory.sqlite3"
MAX_NOTE_CHARS = 5000


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    return conn


@contextmanager
def _connection() -> Iterator[sqlite3.Connection]:
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def remember_user_fact(content: str, category: str = "preference") -> dict[str, Any]:
    note = content.strip()
    category = re.sub(r"[^a-zA-Z0-9_-]", "", category.strip().lower()) or "other"
    if len(note) < 3:
        return {"ok": False, "error": "Escribe un recuerdo de al menos tres caracteres."}
    if len(note) > MAX_NOTE_CHARS:
        return {"ok": False, "error": f"El recuerdo supera el límite de {MAX_NOTE_CHARS} caracteres."}
    if category in {"credential", "credentials", "secret", "secrets", "password"}:
        return {"ok": False, "error": "Las credenciales no se guardan en memoria personal; usa el gestor de credenciales."}
    if re.search(r"(?i)(?:password|contrase(?:ña|na)|api[_ -]?key|token|secret|clave)\s*(?:es|:|=)\s*\S+", note):
        return {"ok": False, "error": "Parece contener una credencial o secreto; no se guardó en memoria personal."}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _connection() as conn:
        existing = conn.execute(
            "SELECT id FROM memories WHERE content = ? COLLATE NOCASE", (note,)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE memories SET category = ?, updated_at = ? WHERE id = ?",
                (category, now, existing["id"]),
            )
            return {"ok": True, "id": existing["id"], "updated": True, "category": category}
        cur = conn.execute(
            "INSERT INTO memories(category, content, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (category, note, now, now),
        )
        return {"ok": True, "id": int(cur.lastrowid), "saved": True, "category": category}


def search_user_memory(query: str = "", category: str = "", limit: int = 8) -> dict[str, Any]:
    limit = max(1, min(int(limit), 20))
    terms = re.findall(r"[\wáéíóúüñ-]+", query.lower(), flags=re.IGNORECASE)
    clauses: list[str] = []
    values: list[Any] = []
    if category.strip():
        clauses.append("category = ?")
        values.append(re.sub(r"[^a-zA-Z0-9_-]", "", category.strip().lower()))
    for term in terms[:8]:
        clauses.append("lower(content) LIKE ?")
        values.append(f"%{term}%")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with _connection() as conn:
        rows = conn.execute(
            f"SELECT id, category, content, created_at, updated_at FROM memories{where} ORDER BY updated_at DESC LIMIT ?",
            (*values, limit),
        ).fetchall()
    return {"ok": True, "count": len(rows), "memories": [dict(row) for row in rows]}


def forget_user_memory(memory_id: int) -> dict[str, Any]:
    if int(memory_id) <= 0:
        return {"ok": False, "error": "El id del recuerdo debe ser un entero positivo."}
    with _connection() as conn:
        cur = conn.execute("DELETE FROM memories WHERE id = ?", (int(memory_id),))
        deleted = cur.rowcount > 0
    return {"ok": deleted, "id": int(memory_id), "deleted": deleted,
            "error": None if deleted else "No encontré un recuerdo con ese id."}
