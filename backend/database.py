"""Dual-backend storage layer supporting PostgreSQL (Neon/Supabase/Vercel Postgres) and SQLite."""

from __future__ import annotations

import json
import os
import sqlite3
import ssl
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlparse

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


def _get_postgres_url() -> str:
    for env_key in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_PRISMA_URL", "POSTGRES_URL_NON_POOLING"):
        val = (os.environ.get(env_key) or "").strip()
        if val.startswith(("postgres://", "postgresql://")):
            return val
    return ""


def is_postgres_enabled() -> bool:
    return bool(_get_postgres_url())


def get_db_info() -> dict[str, Any]:
    if is_postgres_enabled():
        return {
            "engine": "postgresql",
            "persistent": True,
            "label": "PostgreSQL Cloud (Đã đồng bộ vĩnh viễn)",
        }
    if IS_SERVERLESS:
        return {
            "engine": "sqlite_tmp",
            "persistent": False,
            "label": "SQLite Tạm thời (/tmp + Snapshot trình duyệt)",
        }
    return {
        "engine": "sqlite_local",
        "persistent": True,
        "label": "SQLite Cục bộ (Lưu trực tiếp trên máy)",
    }


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class _DBSession:
    """Unified DB-API wrapper abstracting SQLite and PostgreSQL (pg8000)."""

    def __init__(self) -> None:
        self.pg_url = _get_postgres_url()
        self.is_pg = bool(self.pg_url)
        if self.is_pg:
            import pg8000.dbapi

            parsed = urlparse(self.pg_url)
            qs = parse_qs(parsed.query)
            host = parsed.hostname or "localhost"
            port = parsed.port or 5432
            user = unquote(parsed.username or "postgres")
            password = unquote(parsed.password or "")
            database = (parsed.path or "/postgres").lstrip("/")
            sslmode = (qs.get("sslmode", [""])[0] or "").lower()
            use_ssl = sslmode in ("require", "verify-ca", "verify-full") or host not in ("localhost", "127.0.0.1")
            ssl_ctx = ssl.create_default_context() if use_ssl else None
            if ssl_ctx and sslmode == "require":
                # Neon/Supabase poolers sometimes use certificates valid via system CA; default context works,
                # keep standard hostname verification unless explicitly disabled
                pass
            self.conn = pg8000.dbapi.connect(
                user=user,
                password=password,
                host=host,
                port=port,
                database=database,
                ssl_context=ssl_ctx,
                timeout=15,
            )
        else:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
            EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("PRAGMA foreign_keys=ON;")

    def _adapt_sql(self, sql: str) -> str:
        if not self.is_pg:
            return sql
        return sql.replace("?", "%s")

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        cur = self.conn.cursor()
        cur.execute(self._adapt_sql(sql), tuple(params))
        return cur

    def executemany(self, sql: str, seq_of_params: list[tuple[Any, ...]]) -> None:
        if not seq_of_params:
            return
        cur = self.conn.cursor()
        cur.executemany(self._adapt_sql(sql), seq_of_params)

    def insert_returning_id(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> int:
        if self.is_pg:
            cur = self.conn.cursor()
            cur.execute(self._adapt_sql(sql + " RETURNING id"), tuple(params))
            row = cur.fetchone()
            return int(row[0]) if row else 0
        cur = self.conn.execute(sql, tuple(params))
        return int(cur.lastrowid or 0)

    def fetchall(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
        cur = self.execute(sql, params)
        rows = cur.fetchall()
        if not self.is_pg:
            return [dict(r) for r in rows]
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in rows]

    def fetchone(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Optional[dict[str, Any]]:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        if not self.is_pg:
            return dict(row)
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))

    def commit(self) -> None:
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()


def init_db() -> None:
    with _db_lock:
        db = _DBSession()
        try:
            pk_auto = "SERIAL PRIMARY KEY" if db.is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
            stmts = [
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    full_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT NOT NULL DEFAULT ''
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS user_settings (
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    PRIMARY KEY (user_id, key)
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    doc_type TEXT NOT NULL DEFAULT 'thesis',
                    description TEXT NOT NULL DEFAULT '',
                    author_name TEXT NOT NULL DEFAULT '',
                    institution TEXT NOT NULL DEFAULT '',
                    citation_style TEXT NOT NULL DEFAULT 'apa7',
                    target_length TEXT NOT NULL DEFAULT 'medium',
                    auto_search INTEGER NOT NULL DEFAULT 1,
                    humanize_enabled INTEGER NOT NULL DEFAULT 1,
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
                )
                """,
                f"""
                CREATE TABLE IF NOT EXISTS sources (
                    id {pk_auto},
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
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
                    style_meta_json TEXT NOT NULL DEFAULT '{{}}',
                    include_in_references INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """,
                f"""
                CREATE TABLE IF NOT EXISTS evidence_cards (
                    id {pk_auto},
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    section_key TEXT NOT NULL,
                    cite_key TEXT NOT NULL,
                    page_ref TEXT NOT NULL DEFAULT '',
                    claim TEXT NOT NULL,
                    quote TEXT NOT NULL DEFAULT '',
                    data_points TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """,
                f"""
                CREATE TABLE IF NOT EXISTS sections (
                    id {pk_auto},
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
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
                    updated_at TEXT NOT NULL
                )
                """,
                f"""
                CREATE TABLE IF NOT EXISTS agent_logs (
                    id {pk_auto},
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    department INTEGER NOT NULL,
                    agent_name TEXT NOT NULL,
                    level TEXT NOT NULL DEFAULT 'info',
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """,
                "CREATE INDEX IF NOT EXISTS idx_sources_project ON sources(project_id)",
                "CREATE INDEX IF NOT EXISTS idx_evidence_project ON evidence_cards(project_id)",
                "CREATE INDEX IF NOT EXISTS idx_sections_project ON sections(project_id)",
                "CREATE INDEX IF NOT EXISTS idx_logs_project ON agent_logs(project_id)",
            ]
            for s in stmts:
                db.execute(s)
            # Safe migration for existing databases that were created before `user_id` / `humanize_enabled` existed
            try:
                if db.is_pg:
                    db.execute("ALTER TABLE projects ADD COLUMN IF NOT EXISTS user_id TEXT NOT NULL DEFAULT ''")
                    db.execute("ALTER TABLE projects ADD COLUMN IF NOT EXISTS humanize_enabled INTEGER NOT NULL DEFAULT 1")
                else:
                    cols = [r["name"] for r in db.fetchall("PRAGMA table_info(projects)")]
                    if "user_id" not in cols:
                        db.execute("ALTER TABLE projects ADD COLUMN user_id TEXT NOT NULL DEFAULT ''")
                    if "humanize_enabled" not in cols:
                        db.execute("ALTER TABLE projects ADD COLUMN humanize_enabled INTEGER NOT NULL DEFAULT 1")
            except Exception:
                pass
            db.execute("CREATE INDEX IF NOT EXISTS idx_projects_user ON projects(user_id)")
            db.commit()
        finally:
            db.close()


DEFAULT_SETTINGS: dict[str, Any] = {
    "provider": "gemini",
    "pro_unlimited_mode": "true",
    "max_output_tokens": "0",
    "thinking_level": "medium",
    "allow_model_fallback": "false",
    "connected_oauth_label": "",
    "account_tier_status": "",
    "google_oauth_client_id": "",
    "google_oauth_client_secret": "",
    "google_oauth_email": "",
    "google_oauth_access_token": "",
    "google_oauth_refresh_token": "",
    "google_oauth_expires_at": "0",
    "google_user_project_id": "",
    "google_projects_json": "[]",
    "google_billing_enabled": "false",
    "gemini_api_key": "",
    "gemini_fast_model": "gemini-4-hydrogen",
    "gemini_deep_model": "gemini-4-carbon",
    "openai_api_key": "",
    "openai_base_url": "https://api.openai.com/v1",
    "openai_fast_model": "gpt-6.2-sol",
    "openai_deep_model": "gpt-6.3-astra",
    "claude_api_key": "",
    "claude_fast_model": "claude-sonnet-5-5",
    "claude_deep_model": "claude-opus-5-5",
    "deepseek_api_key": "",
    "deepseek_fast_model": "deepseek-flash",
    "deepseek_deep_model": "deepseek-v4-pro",
    "groq_api_key": "",
    "groq_fast_model": "openai/gpt-oss-20b",
    "groq_deep_model": "openai/gpt-oss-120b",
    "openrouter_api_key": "",
    "openrouter_fast_model": "google/gemini-4-hydrogen",
    "openrouter_deep_model": "anthropic/claude-opus-5-5",
    "ollama_base_url": "http://localhost:11434/v1",
    "ollama_model": "qwen3.8:27b",
    "custom_providers_json": "[]",
    "active_custom_id": "",
}


def get_system_secret(name: str) -> str:
    """Gets or creates a persistent random secret stored in the `settings` table."""
    import secrets

    key = f"__sys_{name}"
    with _db_lock:
        db = _DBSession()
        try:
            row = db.fetchone("SELECT value FROM settings WHERE key = ?", (key,))
            if row and row.get("value"):
                return str(row["value"])
            generated = secrets.token_urlsafe(48)
            db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                (key, generated),
            )
            db.commit()
            row2 = db.fetchone("SELECT value FROM settings WHERE key = ?", (key,))
            return str(row2["value"]) if row2 else generated
        finally:
            db.close()


def get_user_settings(user_id: str) -> dict[str, Any]:
    with _db_lock:
        db = _DBSession()
        try:
            rows = db.fetchall(
                "SELECT key, value FROM user_settings WHERE user_id = ?",
                (user_id,),
            )
            stored = {r["key"]: r["value"] for r in rows}
            merged = dict(DEFAULT_SETTINGS)
            merged.update(stored)
            return merged
        finally:
            db.close()


def save_user_settings(user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    with _db_lock:
        db = _DBSession()
        try:
            for k, v in updates.items():
                if k in DEFAULT_SETTINGS and v is not None:
                    db.execute(
                        "INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?) "
                        "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value",
                        (user_id, k, str(v)),
                    )
            db.commit()
        finally:
            db.close()
    return get_user_settings(user_id)


def _hydrate_user(row: dict[str, Any], include_hash: bool = False) -> dict[str, Any]:
    d = dict(row)
    d["is_active"] = bool(d.get("is_active", 1))
    if not include_hash:
        d.pop("password_hash", None)
    return d


def count_users() -> int:
    with _db_lock:
        db = _DBSession()
        try:
            row = db.fetchone("SELECT COUNT(*) AS c FROM users")
            return int(row["c"]) if row else 0
        finally:
            db.close()


def create_user(user_id: str, email: str, full_name: str, password_hash: str, role: str = "user") -> dict[str, Any]:
    ts = now_iso()
    norm_email = email.strip().lower()
    with _db_lock:
        db = _DBSession()
        try:
            db.execute(
                """
                INSERT INTO users (id, email, full_name, password_hash, role, is_active, created_at, last_login_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (user_id, norm_email, full_name.strip(), password_hash, role, ts, ts),
            )
            if role == "admin":
                db.execute("UPDATE projects SET user_id = ? WHERE user_id = ''", (user_id,))
            db.commit()
        finally:
            db.close()
    return get_user_by_id(user_id)  # type: ignore[return-value]


def get_user_by_email(email: str, include_hash: bool = False) -> Optional[dict[str, Any]]:
    with _db_lock:
        db = _DBSession()
        try:
            row = db.fetchone("SELECT * FROM users WHERE email = ?", (email.strip().lower(),))
            return _hydrate_user(row, include_hash=include_hash) if row else None
        finally:
            db.close()


def get_user_by_id(user_id: str, include_hash: bool = False) -> Optional[dict[str, Any]]:
    with _db_lock:
        db = _DBSession()
        try:
            row = db.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
            return _hydrate_user(row, include_hash=include_hash) if row else None
        finally:
            db.close()


def touch_user_login(user_id: str) -> None:
    with _db_lock:
        db = _DBSession()
        try:
            db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_iso(), user_id))
            db.commit()
        finally:
            db.close()


def list_all_users_with_stats() -> list[dict[str, Any]]:
    with _db_lock:
        db = _DBSession()
        try:
            users = db.fetchall("SELECT * FROM users ORDER BY created_at ASC")
            proj_counts = {
                r["user_id"]: int(r["c"])
                for r in db.fetchall("SELECT user_id, COUNT(*) AS c FROM projects GROUP BY user_id")
            }
            word_counts = {
                r["user_id"]: int(r["w"] or 0)
                for r in db.fetchall(
                    "SELECT p.user_id, COALESCE(SUM(s.word_count), 0) AS w "
                    "FROM projects p LEFT JOIN sections s ON s.project_id = p.id GROUP BY p.user_id"
                )
            }
            out = []
            for u in users:
                hu = _hydrate_user(u, include_hash=False)
                hu["project_count"] = proj_counts.get(hu["id"], 0)
                hu["total_words"] = word_counts.get(hu["id"], 0)
                out.append(hu)
            return out
        finally:
            db.close()


def update_user_admin(user_id: str, role: Optional[str] = None, is_active: Optional[bool] = None) -> Optional[dict[str, Any]]:
    fields: dict[str, Any] = {}
    if role in ("admin", "user"):
        fields["role"] = role
    if is_active is not None:
        fields["is_active"] = 1 if is_active else 0
    if not fields:
        return get_user_by_id(user_id)
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [user_id]
    with _db_lock:
        db = _DBSession()
        try:
            db.execute(f"UPDATE users SET {cols} WHERE id = ?", vals)
            db.commit()
        finally:
            db.close()
    return get_user_by_id(user_id)


def delete_user_by_id(user_id: str) -> None:
    with _db_lock:
        db = _DBSession()
        try:
            db.execute("DELETE FROM projects WHERE user_id = ?", (user_id,))
            db.execute("DELETE FROM users WHERE id = ?", (user_id,))
            db.commit()
        finally:
            db.close()


def get_global_admin_stats() -> dict[str, Any]:
    with _db_lock:
        db = _DBSession()
        try:
            total_users = (db.fetchone("SELECT COUNT(*) AS c FROM users") or {}).get("c", 0)
            active_users = (db.fetchone("SELECT COUNT(*) AS c FROM users WHERE is_active = 1") or {}).get("c", 0)
            total_projects = (db.fetchone("SELECT COUNT(*) AS c FROM projects") or {}).get("c", 0)
            completed_projects = (
                db.fetchone("SELECT COUNT(*) AS c FROM projects WHERE status = 'completed'") or {}
            ).get("c", 0)
            total_words = (
                db.fetchone("SELECT COALESCE(SUM(word_count), 0) AS w FROM sections") or {}
            ).get("w", 0)
            return {
                "total_users": int(total_users or 0),
                "active_users": int(active_users or 0),
                "total_projects": int(total_projects or 0),
                "completed_projects": int(completed_projects or 0),
                "total_words": int(total_words or 0),
            }
        finally:
            db.close()


def get_settings() -> dict[str, Any]:
    with _db_lock:
        db = _DBSession()
        try:
            rows = db.fetchall("SELECT key, value FROM settings")
            stored = {r["key"]: r["value"] for r in rows}
            merged = dict(DEFAULT_SETTINGS)
            merged.update(stored)
            return merged
        finally:
            db.close()


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    with _db_lock:
        db = _DBSession()
        try:
            for k, v in updates.items():
                if k in DEFAULT_SETTINGS and v is not None:
                    db.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (k, str(v)),
                    )
            db.commit()
        finally:
            db.close()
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
        db = _DBSession()
        try:
            log_id = db.insert_returning_id(
                """
                INSERT INTO agent_logs (project_id, department, agent_name, level, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (project_id, department, agent_name, level, message, ts),
            )
            db.commit()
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
            db.close()


def get_logs(project_id: str, after_id: int = 0) -> list[dict[str, Any]]:
    with _db_lock:
        db = _DBSession()
        try:
            return db.fetchall(
                "SELECT * FROM agent_logs WHERE project_id = ? AND id > ? ORDER BY id ASC",
                (project_id, after_id),
            )
        finally:
            db.close()


def _hydrate_project(row: dict[str, Any]) -> dict[str, Any]:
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
    d["humanize_enabled"] = bool(d.get("humanize_enabled", 1))
    d["include_sample_as_source"] = bool(d.get("include_sample_as_source", 0))
    if d.get("use_sample_outline") is not None:
        d["use_sample_outline"] = bool(d["use_sample_outline"])
    return d


def create_project(data: dict[str, Any]) -> dict[str, Any]:
    ts = now_iso()
    with _db_lock:
        db = _DBSession()
        try:
            db.execute(
                """
                INSERT INTO projects (
                    id, user_id, title, doc_type, description, author_name, institution,
                    citation_style, target_length, auto_search, humanize_enabled, status,
                    current_department, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'created', 1, ?, ?)
                """,
                (
                    data["id"],
                    data.get("user_id", ""),
                    data["title"],
                    data.get("doc_type", "thesis"),
                    data.get("description", ""),
                    data.get("author_name", ""),
                    data.get("institution", ""),
                    data.get("citation_style", "apa7"),
                    data.get("target_length", "medium"),
                    1 if data.get("auto_search", True) else 0,
                    1 if data.get("humanize_enabled", True) else 0,
                    ts,
                    ts,
                ),
            )
            db.commit()
        finally:
            db.close()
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
        db = _DBSession()
        try:
            db.execute(f"UPDATE projects SET {cols} WHERE id = ?", vals)
            db.commit()
        finally:
            db.close()
    return get_project(project_id)


def get_project(project_id: str) -> Optional[dict[str, Any]]:
    with _db_lock:
        db = _DBSession()
        try:
            row = db.fetchone("SELECT * FROM projects WHERE id = ?", (project_id,))
            return _hydrate_project(row) if row else None
        finally:
            db.close()


def list_projects(user_id: Optional[str] = None) -> list[dict[str, Any]]:
    with _db_lock:
        db = _DBSession()
        try:
            if user_id is not None:
                rows = db.fetchall(
                    "SELECT * FROM projects WHERE user_id = ? ORDER BY updated_at DESC",
                    (user_id,),
                )
            else:
                rows = db.fetchall("SELECT * FROM projects ORDER BY updated_at DESC")
            return [_hydrate_project(r) for r in rows]
        finally:
            db.close()


def get_workspace_stats(user_id: Optional[str] = None) -> dict[str, Any]:
    with _db_lock:
        db = _DBSession()
        try:
            if user_id is not None:
                total_projects = (
                    db.fetchone("SELECT COUNT(*) AS c FROM projects WHERE user_id = ?", (user_id,)) or {}
                ).get("c", 0)
                completed_projects = (
                    db.fetchone(
                        "SELECT COUNT(*) AS c FROM projects WHERE user_id = ? AND status = 'completed'",
                        (user_id,),
                    )
                    or {}
                ).get("c", 0)
                total_words = (
                    db.fetchone(
                        "SELECT COALESCE(SUM(s.word_count), 0) AS w FROM sections s "
                        "JOIN projects p ON p.id = s.project_id WHERE p.user_id = ?",
                        (user_id,),
                    )
                    or {}
                ).get("w", 0)
                total_sources = (
                    db.fetchone(
                        "SELECT COUNT(*) AS c FROM sources sr "
                        "JOIN projects p ON p.id = sr.project_id WHERE p.user_id = ?",
                        (user_id,),
                    )
                    or {}
                ).get("c", 0)
            else:
                total_projects = (db.fetchone("SELECT COUNT(*) AS c FROM projects") or {}).get("c", 0)
                completed_projects = (
                    db.fetchone("SELECT COUNT(*) AS c FROM projects WHERE status = 'completed'") or {}
                ).get("c", 0)
                total_words = (
                    db.fetchone("SELECT COALESCE(SUM(word_count), 0) AS w FROM sections") or {}
                ).get("w", 0)
                total_sources = (db.fetchone("SELECT COUNT(*) AS c FROM sources") or {}).get("c", 0)
            return {
                "total_projects": int(total_projects or 0),
                "completed_projects": int(completed_projects or 0),
                "total_words": int(total_words or 0),
                "total_sources": int(total_sources or 0),
            }
        finally:
            db.close()


def delete_project(project_id: str) -> None:
    with _db_lock:
        db = _DBSession()
        try:
            db.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            db.commit()
        finally:
            db.close()


def next_cite_key(project_id: str) -> str:
    with _db_lock:
        db = _DBSession()
        try:
            row = db.fetchone("SELECT COUNT(*) AS c FROM sources WHERE project_id = ?", (project_id,))
            cnt = int(row["c"]) if row else 0
            return f"SRC-{cnt + 1:02d}"
        finally:
            db.close()


def add_source(project_id: str, data: dict[str, Any]) -> dict[str, Any]:
    ts = now_iso()
    cite_key = data.get("cite_key") or next_cite_key(project_id)
    with _db_lock:
        db = _DBSession()
        try:
            source_id = db.insert_returning_id(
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
            db.commit()
        finally:
            db.close()
    return get_source(source_id)  # type: ignore[return-value]


def _hydrate_source(row: dict[str, Any], include_pages: bool = True) -> dict[str, Any]:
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
        db = _DBSession()
        try:
            row = db.fetchone("SELECT * FROM sources WHERE id = ?", (source_id,))
            return _hydrate_source(row, include_pages=include_pages) if row else None
        finally:
            db.close()


def list_sources(project_id: str, include_pages: bool = False) -> list[dict[str, Any]]:
    with _db_lock:
        db = _DBSession()
        try:
            rows = db.fetchall(
                "SELECT * FROM sources WHERE project_id = ? ORDER BY id ASC",
                (project_id,),
            )
            return [_hydrate_source(r, include_pages=include_pages) for r in rows]
        finally:
            db.close()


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
        db = _DBSession()
        try:
            db.execute(f"UPDATE sources SET {cols} WHERE id = ?", vals)
            db.commit()
        finally:
            db.close()


def delete_source(source_id: int) -> None:
    with _db_lock:
        db = _DBSession()
        try:
            db.execute("DELETE FROM sources WHERE id = ?", (source_id,))
            db.commit()
        finally:
            db.close()


def clear_evidence(project_id: str) -> None:
    with _db_lock:
        db = _DBSession()
        try:
            db.execute("DELETE FROM evidence_cards WHERE project_id = ?", (project_id,))
            db.commit()
        finally:
            db.close()


def add_evidence_cards(project_id: str, cards: list[dict[str, Any]]) -> None:
    if not cards:
        return
    ts = now_iso()
    with _db_lock:
        db = _DBSession()
        try:
            db.executemany(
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
            db.commit()
        finally:
            db.close()


def list_evidence_cards(project_id: str, section_key: Optional[str] = None) -> list[dict[str, Any]]:
    with _db_lock:
        db = _DBSession()
        try:
            if section_key:
                return db.fetchall(
                    "SELECT * FROM evidence_cards WHERE project_id = ? AND section_key = ? ORDER BY id ASC",
                    (project_id, section_key),
                )
            return db.fetchall(
                "SELECT * FROM evidence_cards WHERE project_id = ? ORDER BY id ASC",
                (project_id,),
            )
        finally:
            db.close()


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
        db = _DBSession()
        try:
            db.execute("DELETE FROM sections WHERE project_id = ?", (project_id,))
            db.executemany(
                """
                INSERT INTO sections (
                    project_id, section_key, chapter_number, chapter_title,
                    section_title, level, order_index, notes, word_target,
                    content_md, rendered_md, word_count, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows_to_insert,
            )
            db.commit()
        finally:
            db.close()
    return list_sections(project_id)


def list_sections(project_id: str) -> list[dict[str, Any]]:
    with _db_lock:
        db = _DBSession()
        try:
            return db.fetchall(
                "SELECT * FROM sections WHERE project_id = ? ORDER BY order_index ASC",
                (project_id,),
            )
        finally:
            db.close()


def update_section_by_key(project_id: str, section_key: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = now_iso()
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [project_id, section_key]
    with _db_lock:
        db = _DBSession()
        try:
            db.execute(
                f"UPDATE sections SET {cols} WHERE project_id = ? AND section_key = ?",
                vals,
            )
            db.commit()
        finally:
            db.close()


def export_project_snapshot(project_id: str) -> Optional[dict[str, Any]]:
    proj = get_project(project_id)
    if not proj:
        return None
    sources = list_sources(project_id, include_pages=True)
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


def restore_project_snapshot(snapshot: dict[str, Any], owner_user_id: Optional[str] = None) -> Optional[dict[str, Any]]:
    proj = snapshot.get("project")
    if not proj or not proj.get("id"):
        return None
    pid = str(proj["id"])
    existing = get_project(pid)
    if existing:
        return existing

    ts = now_iso()
    with _db_lock:
        db = _DBSession()
        try:
            db.execute(
                """
                INSERT INTO projects (
                    id, user_id, title, doc_type, description, author_name, institution,
                    citation_style, target_length, auto_search, status,
                    current_department, detected_sample_source_id, use_sample_outline,
                    include_sample_as_source, template_style_json, outline_json,
                    bibliography_json, qa_report_json, docx_path, pdf_path,
                    error_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, ?)
                ON CONFLICT(id) DO NOTHING
                """,
                (
                    pid,
                    owner_user_id if owner_user_id is not None else proj.get("user_id", ""),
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
                new_id = db.insert_returning_id(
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
                if old_id is not None and new_id:
                    id_remap[int(old_id)] = int(new_id)

            old_sample_id = proj.get("detected_sample_source_id")
            if old_sample_id and int(old_sample_id) in id_remap:
                db.execute(
                    "UPDATE projects SET detected_sample_source_id = ? WHERE id = ?",
                    (id_remap[int(old_sample_id)], pid),
                )

            for sec in snapshot.get("sections") or []:
                db.execute(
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
                db.execute(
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
                db.execute(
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

            db.commit()
        finally:
            db.close()
    return get_project(pid)
