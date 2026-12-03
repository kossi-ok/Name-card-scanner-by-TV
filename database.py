import sqlite3
import os
import re
from typing import Optional, List, Dict, Any, Tuple

SQLITE_PATH = os.path.join(os.path.dirname(__file__), "contacts.db")


def _database_url() -> str:
    # Read lazily so .env loaded after import is still respected
    return os.getenv("DATABASE_URL", "").strip()


def _use_pg() -> bool:
    return bool(_database_url())


def _run(sql: str, params: tuple = (), fetch: str = "none"):
    """
    Runs one statement on Postgres (if DATABASE_URL is set) or SQLite.
    fetch: 'all' -> list[dict], 'one' -> dict|None, 'id' -> new row id, 'count' -> affected rows, 'none'
    """
    if _use_pg():
        import psycopg
        from psycopg.rows import dict_row

        sql = sql.replace("?", "%s")
        if fetch == "id":
            sql += " RETURNING id"
        with psycopg.connect(_database_url(), row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                if fetch == "all":
                    return [dict(r) for r in cur.fetchall()]
                if fetch == "one":
                    row = cur.fetchone()
                    return dict(row) if row else None
                if fetch == "id":
                    return cur.fetchone()["id"]
                if fetch == "count":
                    return cur.rowcount
                return None

    conn = sqlite3.connect(SQLITE_PATH)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        result = None
        if fetch == "all":
            result = [dict(r) for r in cur.fetchall()]
        elif fetch == "one":
            row = cur.fetchone()
            result = dict(row) if row else None
        elif fetch == "id":
            result = cur.lastrowid
        elif fetch == "count":
            result = cur.rowcount
        conn.commit()
        return result
    finally:
        conn.close()


def _join(value) -> str:
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return value or ""


def init_db():
    """Creates the contacts table (per-user isolation via user_id)."""
    if _use_pg():
        _run("""
            CREATE TABLE IF NOT EXISTS contacts (
                id SERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                full_name TEXT NOT NULL,
                job_title TEXT,
                company TEXT,
                phones TEXT,
                emails TEXT,
                website TEXT,
                address TEXT,
                notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
    else:
        _run("""
            CREATE TABLE IF NOT EXISTS contacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                full_name TEXT NOT NULL,
                job_title TEXT,
                company TEXT,
                phones TEXT,
                emails TEXT,
                website TEXT,
                address TEXT,
                notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
    _run("CREATE INDEX IF NOT EXISTS idx_user_id ON contacts (user_id)")
    _run("CREATE INDEX IF NOT EXISTS idx_user_name ON contacts (user_id, full_name)")


def add_contact(user_id: int, contact: Dict[str, Any]) -> int:
    """Inserts a contact tied to the specific user_id."""
    return _run("""
        INSERT INTO contacts (user_id, full_name, job_title, company, phones, emails, website, address, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        user_id,
        contact.get("full_name") or "Unknown Contact",
        contact.get("job_title") or "",
        contact.get("company") or "",
        _join(contact.get("phones")),
        _join(contact.get("emails")),
        contact.get("website") or "",
        contact.get("address") or "",
        contact.get("notes") or "",
    ), fetch="id")


def get_user_contacts(user_id: int, limit: int = 10, offset: int = 0) -> List[Dict[str, Any]]:
    """Fetches paginated contacts for a specific user (newest first)."""
    return _run("""
        SELECT * FROM contacts
        WHERE user_id = ?
        ORDER BY created_at DESC, id DESC
        LIMIT ? OFFSET ?
    """, (user_id, limit, offset), fetch="all")


def count_user_contacts(user_id: int) -> int:
    row = _run("SELECT COUNT(*) AS n FROM contacts WHERE user_id = ?", (user_id,), fetch="one")
    return int(row["n"]) if row else 0


def search_contacts(user_id: int, query: str) -> List[Dict[str, Any]]:
    """Searches a user's contacts by name, company, title, email or phone."""
    like = "ILIKE" if _use_pg() else "LIKE"
    q = f"%{query}%"
    return _run(f"""
        SELECT * FROM contacts
        WHERE user_id = ? AND (
            full_name {like} ? OR
            company {like} ? OR
            job_title {like} ? OR
            emails {like} ? OR
            phones {like} ?
        )
        ORDER BY created_at DESC, id DESC
        LIMIT 20
    """, (user_id, q, q, q, q, q), fetch="all")


def get_contact_by_id(user_id: int, contact_id: int) -> Optional[Dict[str, Any]]:
    return _run("SELECT * FROM contacts WHERE user_id = ? AND id = ?", (user_id, contact_id), fetch="one")


def delete_contact(user_id: int, contact_id: int) -> bool:
    n = _run("DELETE FROM contacts WHERE user_id = ? AND id = ?", (user_id, contact_id), fetch="count")
    return bool(n and n > 0)


def get_all_contacts_for_export(user_id: int) -> List[Dict[str, Any]]:
    return _run("SELECT * FROM contacts WHERE user_id = ? ORDER BY full_name ASC", (user_id,), fetch="all")


def _clean_phone(phone: str) -> str:
    return re.sub(r"\D", "", phone)


def _as_list(value) -> List[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    return (value or "").split(",")


def find_duplicate_contact(user_id: int, contact: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    """
    Checks whether a contact already exists for this user, by:
    1. Email  2. Phone (normalized digits)  3. Full name + company
    Returns (matching_contact, reason) or (None, "").
    """
    existing_contacts = _run("SELECT * FROM contacts WHERE user_id = ?", (user_id,), fetch="all")
    if not existing_contacts:
        return None, ""

    new_emails = [e.strip().lower() for e in _as_list(contact.get("emails")) if e.strip()]
    new_phones = [_clean_phone(p) for p in _as_list(contact.get("phones")) if _clean_phone(p)]
    new_name = (contact.get("full_name") or "").strip().lower()
    new_company = (contact.get("company") or "").strip().lower()

    for exist in existing_contacts:
        exist_emails = [e.strip().lower() for e in (exist.get("emails") or "").split(",") if e.strip()]
        exist_phones = [_clean_phone(p) for p in (exist.get("phones") or "").split(",") if _clean_phone(p)]
        exist_name = (exist.get("full_name") or "").strip().lower()
        exist_company = (exist.get("company") or "").strip().lower()

        for email in new_emails:
            if email in exist_emails:
                return exist, f"matching email '{email}'"

        for phone in new_phones:
            for ex_phone in exist_phones:
                if phone == ex_phone or (
                    len(phone) >= 7 and len(ex_phone) >= 7
                    and (phone.endswith(ex_phone[-7:]) or ex_phone.endswith(phone[-7:]))
                ):
                    return exist, "matching phone number"

        if new_name and new_name == exist_name:
            if new_company and new_company == exist_company:
                return exist, f"matching name & company '{exist['full_name']}'"
            if not new_company and not exist_company:
                return exist, f"matching name '{exist['full_name']}'"

    return None, ""


def update_contact(user_id: int, contact_id: int, contact: Dict[str, Any]) -> bool:
    """Updates an existing contact with new information."""
    n = _run("""
        UPDATE contacts
        SET full_name = ?, job_title = ?, company = ?, phones = ?, emails = ?,
            website = ?, address = ?, notes = ?
        WHERE user_id = ? AND id = ?
    """, (
        contact.get("full_name") or "Unknown Contact",
        contact.get("job_title") or "",
        contact.get("company") or "",
        _join(contact.get("phones")),
        _join(contact.get("emails")),
        contact.get("website") or "",
        contact.get("address") or "",
        contact.get("notes") or "",
        user_id,
        contact_id,
    ), fetch="count")
    return bool(n and n > 0)
