"""SQLite storage and repository helpers for the AI Report & Thesis Company."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
IS_SERVERLESS = bool(
    os.environ.get("VERCEL")
    or os.environ.get("VERCEL_ENV")
    or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
)
DATA_DIR = (Path(tempfile.gettempdir()) / "scholarstudio_data") if IS_SERVERLESS else (BASE_DIR / "data")
UPLOADS_DIR = DATA_DIR / "uploads"
EXPORTS_DIR = DATA_DIR / "exports"
DB_PATH = DATA_DIR / "company.db"

_db_lock = threading.RLock()


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    with _db_lock:
        conn = get_conn()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    doc_type TEXT NOT NULL DEFAULT 'thesis',
                    description TEXT NOT NULL DEFAULT '',
                    author_name TEXT NOT NULL DEFAULT '',
                    institution TEXT NOT NULL DEFAULT '',
                    citation_style TEXT NOT NULL DEFAULT 'apa7',
                    target_length TEXT NOT NULL DEFAULT 'medium',
                    auto_search INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'created',
                    current_department INTEGER NOT NULL DEFAULT 1,
                    detected_sample_source_id INTEGER,
                    use_sample_outline INTEGER,
                    include_sample_as_source INTEGER NOT NULL DEFAULT 0,
                    template_style_json TEXT NOT NULL DEFAULT '{}',
                    outline_json TEXT NOT NULL DEFAULT '[]',
                    bibliography_json TEXT NOT NULL DEFAULT '[]',
                    qa_report_json TEXT NOT NULL DEFAULT '{}',
                    docx_path TEXT NOT NULL DEFAULT '',
                    pdf_path TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    cite_key TEXT NOT NULL,
                    source_type TEXT NOT NULL DEFAULT 'uploaded_file',
                    filename TEXT NOT NULL DEFAULT '',
                    file_path TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    authors_json TEXT NOT NULL DEFAULT '[]',
                    year TEXT NOT NULL DEFAULT '',
                    venue TEXT NOT NULL DEFAULT '',
                    doi TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    abstract TEXT NOT NULL DEFAULT '',
                    is_sample_candidate INTEGER NOT NULL DEFAULT 0,
                    sample_reason TEXT NOT NULL DEFAULT '',
                    headings_json TEXT NOT NULL DEFAULT '[]',
                    pages_json TEXT NOT NULL DEFAULT '[]',
                    style_meta_json TEXT NOT NULL DEFAULT '{}',
                    include_in_references INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS evidence_cards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    section_key TEXT NOT NULL,
                    cite_key TEXT NOT NULL,
                    page_ref TEXT NOT NULL DEFAULT '',
                    claim TEXT NOT NULL,
                    quote TEXT NOT NULL DEFAULT '',
                    data_points TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS sections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    section_key TEXT NOT NULL,
                    chapter_number TEXT NOT NULL DEFAULT '',
                    chapter_title TEXT NOT NULL DEFAULT '',
                    section_title TEXT NOT NULL,
                    level INTEGER NOT NULL DEFAULT 2,
                    order_index INTEGER NOT NULL DEFAULT 0,
                    notes TEXT NOT NULL DEFAULT '',
                    word_target INTEGER NOT NULL DEFAULT 400,
                    content_md TEXT NOT NULL DEFAULT '',
                    rendered_md TEXT NOT NULL DEFAULT '',
                    word_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS agent_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    department INTEGER NOT NULL,
                    agent_name TEXT NOT NULL,
                    level TEXT NOT NULL DEFAULT 'info',
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
                );
                """
            )
            conn.commit()
        finally:
            conn.close()


DEFAULT_SETTINGS: dict[str, Any] = {
    "provider": "gemini",
    "gemini_api_key": "",
    "gemini_fast_model": "gemini-3.5-flash-lite",
    "gemini_deep_model": "gemini-3.5-flash-lite",
    "openai_api_key": "",
    "openai_base_url": "https://api.openai.com/v1",
    "openai_fast_model": "gpt-4o-mini",
    "openai_deep_model": "gpt-4o",
    "ollama_base_url": "http://localhost:11434/v1",
    "ollama_model": "qwen2.5:14b",
}


def get_settings() -> dict[str, Any]:
    with _db_lock:
        conn = get_conn()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            stored = {r["key"]: r["value"] for r in rows}
            merged = dict(DEFAULT_SETTINGS)
            merged.update(stored)
            return merged
        finally:
            conn.close()


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    with _db_lock:
        conn = get_conn()
        try:
            for k, v in updates.items():
                if k in DEFAULT_SETTINGS and v is not None:
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (k, str(v)),
                    )
            conn.commit()
        finally:
            conn.close()
    return get_settings()


def add_log(
    project_id: str,
    department: int,
    agent_name: str,
    message: str,
    level: str = "info",
) -> dict[str, Any]:
    ts = now_iso()
    with _db_lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO agent_logs (project_id, department, agent_name, level, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (project_id, department, agent_name, level, message, ts),
            )
            log_id = cur.lastrowid
            conn.commit()
            return {
                "id": log_id,
                "project_id": project_id,
                "department": department,
                "agent_name": agent_name,
                "level": level,
                "message": message,
                "created_at": ts,
            }
        finally:
            conn.close()


def get_logs(project_id: str, after_id: int = 0) -> list[dict[str, Any]]:
    with _db_lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM agent_logs WHERE project_id = ? AND id > ? ORDER BY id ASC",
                (project_id, after_id),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def _hydrate_project(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for field, fallback in (
        ("template_style_json", {}),
        ("outline_json", []),
        ("bibliography_json", []),
        ("qa_report_json", {}),
    ):
        raw = d.get(field) or ""
        try:
            d[field.replace("_json", "")] = json.loads(raw) if raw else fallback
        except Exception:
            d[field.replace("_json", "")] = fallback
    d["auto_search"] = bool(d.get("auto_search", 1))
    d["include_sample_as_source"] = bool(d.get("include_sample_as_source", 0))
    if d.get("use_sample_outline") is not None:
        d["use_sample_outline"] = bool(d["use_sample_outline"])
    return d


def create_project(data: dict[str, Any]) -> dict[str, Any]:
    ts = now_iso()
    with _db_lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO projects (
                    id, title, doc_type, description, author_name, institution,
                    citation_style, target_length, auto_search, status,
                    current_department, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'created', 1, ?, ?)
                """,
                (
                    data["id"],
                    data["title"],
                    data.get("doc_type", "thesis"),
                    data.get("description", ""),
                    data.get("author_name", ""),
                    data.get("institution", ""),
                    data.get("citation_style", "apa7"),
                    data.get("target_length", "medium"),
                    1 if data.get("auto_search", True) else 0,
                    ts,
                    ts,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return get_project(data["id"])  # type: ignore[return-value]


def update_project(project_id: str, **fields: Any) -> Optional[dict[str, Any]]:
    if not fields:
        return get_project(project_id)
    json_map = {
        "template_style": "template_style_json",
        "outline": "outline_json",
        "bibliography": "bibliography_json",
        "qa_report": "qa_report_json",
    }
    db_fields: dict[str, Any] = {}
    for k, v in fields.items():
        if k in json_map:
            db_fields[json_map[k]] = json.dumps(v, ensure_ascii=False)
        elif isinstance(v, bool):
            db_fields[k] = 1 if v else 0
        else:
            db_fields[k] = v
    db_fields["updated_at"] = now_iso()

    cols = ", ".join(f"{col} = ?" for col in db_fields)
    vals = list(db_fields.values()) + [project_id]
    with _db_lock:
        conn = get_conn()
        try:
            conn.execute(f"UPDATE projects SET {cols} WHERE id = ?", vals)
            conn.commit()
        finally:
            conn.close()
    return get_project(project_id)


def get_project(project_id: str) -> Optional[dict[str, Any]]:
    with _db_lock:
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return _hydrate_project(row) if row else None
        finally:
            conn.close()


def list_projects() -> list[dict[str, Any]]:
    with _db_lock:
        conn = get_conn()
        try:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
            return [_hydrate_project(r) for r in rows]
        finally:
            conn.close()


def delete_project(project_id: str) -> None:
    with _db_lock:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            conn.commit()
        finally:
            conn.close()


def next_cite_key(project_id: str) -> str:
    with _db_lock:
        conn = get_conn()
        try:
            cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM sources WHERE project_id = ?", (project_id,)
            ).fetchone()["c"]
            return f"SRC-{cnt + 1:02d}"
        finally:
            conn.close()


def add_source(project_id: str, data: dict[str, Any]) -> dict[str, Any]:
    ts = now_iso()
    cite_key = data.get("cite_key") or next_cite_key(project_id)
    with _db_lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO sources (
                    project_id, cite_key, source_type, filename, file_path,
                    title, authors_json, year, venue, doi, url, abstract,
                    is_sample_candidate, sample_reason, headings_json,
                    pages_json, style_meta_json, include_in_references, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    cite_key,
                    data.get("source_type", "uploaded_file"),
                    data.get("filename", ""),
                    data.get("file_path", ""),
                    data.get("title", ""),
                    json.dumps(data.get("authors", []), ensure_ascii=False),
                    str(data.get("year", "")),
                    data.get("venue", ""),
                    data.get("doi", ""),
                    data.get("url", ""),
                    data.get("abstract", ""),
                    1 if data.get("is_sample_candidate", False) else 0,
                    data.get("sample_reason", ""),
                    json.dumps(data.get("headings", []), ensure_ascii=False),
                    json.dumps(data.get("pages", []), ensure_ascii=False),
                    json.dumps(data.get("style_meta", {}), ensure_ascii=False),
                    1 if data.get("include_in_references", True) else 0,
                    ts,
                ),
            )
            source_id = cur.lastrowid
            conn.commit()
        finally:
            conn.close()
    return get_source(source_id)  # type: ignore[return-value]


def _hydrate_source(row: sqlite3.Row, include_pages: bool = True) -> dict[str, Any]:
    d = dict(row)
    d["authors"] = json.loads(d.pop("authors_json", "[]") or "[]")
    d["headings"] = json.loads(d.pop("headings_json", "[]") or "[]")
    d["style_meta"] = json.loads(d.pop("style_meta_json", "{}") or "{}")
    pages = json.loads(d.pop("pages_json", "[]") or "[]")
    d["page_count"] = len(pages)
    if include_pages:
        d["pages"] = pages
    d["is_sample_candidate"] = bool(d.get("is_sample_candidate", 0))
    d["include_in_references"] = bool(d.get("include_in_references", 1))
    return d


def get_source(source_id: int, include_pages: bool = True) -> Optional[dict[str, Any]]:
    with _db_lock:
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
            return _hydrate_source(row, include_pages=include_pages) if row else None
        finally:
            conn.close()


def list_sources(project_id: str, include_pages: bool = False) -> list[dict[str, Any]]:
    with _db_lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM sources WHERE project_id = ? ORDER BY id ASC",
                (project_id,),
            ).fetchall()
            return [_hydrate_source(r, include_pages=include_pages) for r in rows]
        finally:
            conn.close()


def update_source(source_id: int, **fields: Any) -> None:
    if not fields:
        return
    db_fields: dict[str, Any] = {}
    for k, v in fields.items():
        if k in ("authors", "headings", "pages", "style_meta"):
            db_fields[f"{k}_json"] = json.dumps(v, ensure_ascii=False)
        elif isinstance(v, bool):
            db_fields[k] = 1 if v else 0
        else:
            db_fields[k] = v
    cols = ", ".join(f"{c} = ?" for c in db_fields)
    vals = list(db_fields.values()) + [source_id]
    with _db_lock:
        conn = get_conn()
        try:
            conn.execute(f"UPDATE sources SET {cols} WHERE id = ?", vals)
            conn.commit()
        finally:
            conn.close()


def clear_evidence(project_id: str) -> None:
    with _db_lock:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM evidence_cards WHERE project_id = ?", (project_id,))
            conn.commit()
        finally:
            conn.close()


def add_evidence_cards(project_id: str, cards: list[dict[str, Any]]) -> None:
    if not cards:
        return
    ts = now_iso()
    with _db_lock:
        conn = get_conn()
        try:
            conn.executemany(
                """
                INSERT INTO evidence_cards (
                    project_id, section_key, cite_key, page_ref, claim, quote, data_points, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        project_id,
                        str(c.get("section_key", "")),
                        str(c.get("cite_key", "")),
                        str(c.get("page_ref", "")),
                        str(c.get("claim", "")),
                        str(c.get("quote", "")),
                        str(c.get("data_points", "")),
                        ts,
                    )
                    for c in cards
                    if c.get("claim")
                ],
            )
            conn.commit()
        finally:
            conn.close()


def list_evidence_cards(project_id: str, section_key: Optional[str] = None) -> list[dict[str, Any]]:
    with _db_lock:
        conn = get_conn()
        try:
            if section_key:
                rows = conn.execute(
                    "SELECT * FROM evidence_cards WHERE project_id = ? AND section_key = ? ORDER BY id ASC",
                    (project_id, section_key),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM evidence_cards WHERE project_id = ? ORDER BY id ASC",
                    (project_id,),
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def sync_sections_from_outline(project_id: str, outline: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Synchronizes the flat `sections` table from the hierarchical `outline` chapters."""
    ts = now_iso()
    existing = {s["section_key"]: s for s in list_sections(project_id)}
    rows_to_insert: list[tuple[Any, ...]] = []
    order_idx = 0

    for ch in outline:
        ch_num = str(ch.get("number", "")).strip()
        ch_title = str(ch.get("title", "")).strip()
        sub_sections = ch.get("sections") or []
        if not sub_sections:
            sec_key = ch_num or f"CH-{order_idx + 1}"
            prev = existing.get(sec_key, {})
            rows_to_insert.append(
                (
                    project_id,
                    sec_key,
                    ch_num,
                    ch_title,
                    ch_title,
                    1,
                    order_idx,
                    str(ch.get("notes", "")),
                    int(ch.get("word_target", 500)),
                    prev.get("content_md", ""),
                    prev.get("rendered_md", ""),
                    prev.get("word_count", 0),
                    prev.get("status", "pending"),
                    ts,
                )
            )
            order_idx += 1
        else:
            for sec in sub_sections:
                sec_key = str(sec.get("number") or sec.get("id") or f"{ch_num}.{order_idx + 1}").strip()
                sec_title = str(sec.get("title", "")).strip()
                prev = existing.get(sec_key, {})
                rows_to_insert.append(
                    (
                        project_id,
                        sec_key,
                        ch_num,
                        ch_title,
                        sec_title,
                        2,
                        order_idx,
                        str(sec.get("notes", "")),
                        int(sec.get("word_target", 450)),
                        prev.get("content_md", ""),
                        prev.get("rendered_md", ""),
                        prev.get("word_count", 0),
                        prev.get("status", "pending"),
                        ts,
                    )
                )
                order_idx += 1

    with _db_lock:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM sections WHERE project_id = ?", (project_id,))
            conn.executemany(
                """
                INSERT INTO sections (
                    project_id, section_key, chapter_number, chapter_title,
                    section_title, level, order_index, notes, word_target,
                    content_md, rendered_md, word_count, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows_to_insert,
            )
            conn.commit()
        finally:
            conn.close()
    return list_sections(project_id)


def list_sections(project_id: str) -> list[dict[str, Any]]:
    with _db_lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM sections WHERE project_id = ? ORDER BY order_index ASC",
                (project_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def update_section_by_key(project_id: str, section_key: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = now_iso()
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [project_id, section_key]
    with _db_lock:
        conn = get_conn()
        try:
            conn.execute(
                f"UPDATE sections SET {cols} WHERE project_id = ? AND section_key = ?",
                vals,
            )
            conn.commit()
        finally:
            conn.close()


def export_project_snapshot(project_id: str) -> Optional[dict[str, Any]]:
    """Exports full project state so browser localStorage can guard against serverless /tmp resets."""
    proj = get_project(project_id)
    if not proj:
        return None
    sources = list_sources(project_id, include_pages=True)
    # Trim ultra-large page arrays per source when snapshotting to browser storage
    compact_sources = []
    for s in sources:
        sc = dict(s)
        pages = sc.get("pages") or []
        sc["pages"] = [{"page": p.get("page", 1), "text": str(p.get("text", ""))[:3500]} for p in pages[:15]]
        compact_sources.append(sc)
    return {
        "project": proj,
        "sources": compact_sources,
        "sections": list_sections(project_id),
        "evidence": list_evidence_cards(project_id),
        "logs": get_logs(project_id, after_id=0)[-80:],
    }


def restore_project_snapshot(snapshot: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Re-hydrates a project into SQLite if a Vercel serverless instance cold-started."""
    proj = snapshot.get("project")
    if not proj or not proj.get("id"):
        return None
    pid = str(proj["id"])
    existing = get_project(pid)
    if existing:
        return existing

    ts = now_iso()
    with _db_lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO projects (
                    id, title, doc_type, description, author_name, institution,
                    citation_style, target_length, auto_search, status,
                    current_department, detected_sample_source_id, use_sample_outline,
                    include_sample_as_source, template_style_json, outline_json,
                    bibliography_json, qa_report_json, docx_path, pdf_path,
                    error_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, ?)
                """,
                (
                    pid,
                    proj.get("title", "Dự án khôi phục"),
                    proj.get("doc_type", "thesis"),
                    proj.get("description", ""),
                    proj.get("author_name", ""),
                    proj.get("institution", ""),
                    proj.get("citation_style", "vn_moet"),
                    proj.get("target_length", "medium"),
                    1 if proj.get("auto_search", True) else 0,
                    proj.get("status", "created"),
                    int(proj.get("current_department", 1)),
                    proj.get("detected_sample_source_id"),
                    (1 if proj["use_sample_outline"] else 0) if proj.get("use_sample_outline") is not None else None,
                    1 if proj.get("include_sample_as_source", False) else 0,
                    json.dumps(proj.get("template_style") or {}, ensure_ascii=False),
                    json.dumps(proj.get("outline") or [], ensure_ascii=False),
                    json.dumps(proj.get("bibliography") or [], ensure_ascii=False),
                    json.dumps(proj.get("qa_report") or {}, ensure_ascii=False),
                    proj.get("error_message", ""),
                    proj.get("created_at") or ts,
                    ts,
                ),
            )

            id_remap: dict[int, int] = {}
            for s in snapshot.get("sources") or []:
                old_id = s.get("id")
                cur = conn.execute(
                    """
                    INSERT INTO sources (
                        project_id, cite_key, source_type, filename, file_path,
                        title, authors_json, year, venue, doi, url, abstract,
                        is_sample_candidate, sample_reason, headings_json,
                        pages_json, style_meta_json, include_in_references, created_at
                    ) VALUES (?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        s.get("cite_key", "SRC-01"),
                        s.get("source_type", "uploaded_file"),
                        s.get("filename", ""),
                        s.get("title", ""),
                        json.dumps(s.get("authors") or [], ensure_ascii=False),
                        str(s.get("year") or ""),
                        s.get("venue", ""),
                        s.get("doi", ""),
                        s.get("url", ""),
                        s.get("abstract", ""),
                        1 if s.get("is_sample_candidate") else 0,
                        s.get("sample_reason", ""),
                        json.dumps(s.get("headings") or [], ensure_ascii=False),
                        json.dumps(s.get("pages") or [], ensure_ascii=False),
                        json.dumps(s.get("style_meta") or {}, ensure_ascii=False),
                        1 if s.get("include_in_references", True) else 0,
                        s.get("created_at") or ts,
                    ),
                )
                if old_id is not None and cur.lastrowid is not None:
                    id_remap[int(old_id)] = int(cur.lastrowid)

            old_sample_id = proj.get("detected_sample_source_id")
            if old_sample_id and int(old_sample_id) in id_remap:
                conn.execute(
                    "UPDATE projects SET detected_sample_source_id = ? WHERE id = ?",
                    (id_remap[int(old_sample_id)], pid),
                )

            for sec in snapshot.get("sections") or []:
                conn.execute(
                    """
                    INSERT INTO sections (
                        project_id, section_key, chapter_number, chapter_title,
                        section_title, level, order_index, notes, word_target,
                        content_md, rendered_md, word_count, status, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        sec.get("section_key", "1.1"),
                        sec.get("chapter_number", ""),
                        sec.get("chapter_title", ""),
                        sec.get("section_title", ""),
                        int(sec.get("level", 2)),
                        int(sec.get("order_index", 0)),
                        sec.get("notes", ""),
                        int(sec.get("word_target", 450)),
                        sec.get("content_md", ""),
                        sec.get("rendered_md", ""),
                        int(sec.get("word_count", 0)),
                        sec.get("status", "pending"),
                        sec.get("updated_at") or ts,
                    ),
                )

            for ev in snapshot.get("evidence") or []:
                conn.execute(
                    """
                    INSERT INTO evidence_cards (
                        project_id, section_key, cite_key, page_ref, claim, quote, data_points, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        ev.get("section_key", ""),
                        ev.get("cite_key", ""),
                        ev.get("page_ref", ""),
                        ev.get("claim", ""),
                        ev.get("quote", ""),
                        ev.get("data_points", ""),
                        ev.get("created_at") or ts,
                    ),
                )

            for lg in snapshot.get("logs") or []:
                conn.execute(
                    """
                    INSERT INTO agent_logs (project_id, department, agent_name, level, message, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        int(lg.get("department", 1)),
                        lg.get("agent_name", "Hệ thống"),
                        lg.get("level", "info"),
                        lg.get("message", ""),
                        lg.get("created_at") or ts,
                    ),
                )

            conn.commit()
        finally:
            conn.close()
    return get_project(pid)
