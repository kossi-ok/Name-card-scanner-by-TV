import sqlite3
import os
import re
from typing import Optional, List, Dict, Any, Tuple

DB_PATH = os.path.join(os.path.dirname(__file__), "contacts.db")

def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Initializes the database table with per-user tenant isolation."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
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
    # Index for fast user-specific lookups
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_user_id ON contacts (user_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_user_name ON contacts (user_id, full_name)")
    conn.commit()
    conn.close()

def add_contact(user_id: int, contact: Dict[str, Any]) -> int:
    """Inserts a contact tied to the specific user_id."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO contacts (user_id, full_name, job_title, company, phones, emails, website, address, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        user_id,
        contact.get("full_name") or "Unknown Contact",
        contact.get("job_title", ""),
        contact.get("company", ""),
        ", ".join(contact.get("phones", [])) if isinstance(contact.get("phones"), list) else contact.get("phones", ""),
        ", ".join(contact.get("emails", [])) if isinstance(contact.get("emails"), list) else contact.get("emails", ""),
        contact.get("website", ""),
        contact.get("address", ""),
        contact.get("notes", "")
    ))
    contact_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return contact_id

def get_user_contacts(user_id: int, limit: int = 10, offset: int = 0) -> List[Dict[str, Any]]:
    """Fetches paginated contacts for a specific user."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM contacts 
        WHERE user_id = ? 
        ORDER BY created_at DESC 
        LIMIT ? OFFSET ?
    """, (user_id, limit, offset))
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]

def count_user_contacts(user_id: int) -> int:
    """Returns the total number of contacts for a specific user."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM contacts WHERE user_id = ?", (user_id,))
    count = cursor.fetchone()[0]
    conn.close()
    return count

def search_contacts(user_id: int, query: str) -> List[Dict[str, Any]]:
    """Searches a user's contacts by name, company, email, or title."""
    conn = get_connection()
    cursor = conn.cursor()
    q = f"%{query}%"
    cursor.execute("""
        SELECT * FROM contacts 
        WHERE user_id = ? AND (
            full_name LIKE ? OR 
            company LIKE ? OR 
            job_title LIKE ? OR 
            emails LIKE ? OR
            phones LIKE ?
        )
        ORDER BY created_at DESC
        LIMIT 20
    """, (user_id, q, q, q, q, q))
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]

def get_contact_by_id(user_id: int, contact_id: int) -> Optional[Dict[str, Any]]:
    """Retrieves a single contact belonging to user_id."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM contacts WHERE user_id = ? AND id = ?", (user_id, contact_id))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def delete_contact(user_id: int, contact_id: int) -> bool:
    """Deletes a contact ensuring it belongs to the user."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM contacts WHERE user_id = ? AND id = ?", (user_id, contact_id))
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    return affected > 0

def get_all_contacts_for_export(user_id: int) -> List[Dict[str, Any]]:
    """Returns all contacts for a user for CSV export."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM contacts WHERE user_id = ? ORDER BY full_name ASC", (user_id,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]

def _clean_phone(phone: str) -> str:
    """Extract digits only from phone string."""
    return re.sub(r"\D", "", phone)

def find_duplicate_contact(user_id: int, contact: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    """
    Checks if contact details already exist for this user.
    Matches by:
    1. Email address
    2. Phone number (normalized digits)
    3. Full name + Company
    Returns (matching_contact_dict, reason_str) or (None, "")
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM contacts WHERE user_id = ?", (user_id,))
    existing_contacts = [dict(row) for row in cursor.fetchall()]
    conn.close()

    if not existing_contacts:
        return None, ""

    new_emails = [e.strip().lower() for e in (contact.get("emails") if isinstance(contact.get("emails"), list) else (contact.get("emails") or "").split(",")) if e.strip()]
    new_phones = [_clean_phone(p) for p in (contact.get("phones") if isinstance(contact.get("phones"), list) else (contact.get("phones") or "").split(",")) if _clean_phone(p)]
    new_name = (contact.get("full_name") or "").strip().lower()
    new_company = (contact.get("company") or "").strip().lower()

    for exist in existing_contacts:
        exist_emails = [e.strip().lower() for e in (exist.get("emails") or "").split(",") if e.strip()]
        exist_phones = [_clean_phone(p) for p in (exist.get("phones") or "").split(",") if _clean_phone(p)]
        exist_name = (exist.get("full_name") or "").strip().lower()
        exist_company = (exist.get("company") or "").strip().lower()

        # 1. Email match
        for email in new_emails:
            if email in exist_emails:
                return exist, f"matching email '{email}'"

        # 2. Phone match (matching digits, at least 7 digits)
        for phone in new_phones:
            for ex_phone in exist_phones:
                if phone and ex_phone:
                    if phone == ex_phone or (len(phone) >= 7 and len(ex_phone) >= 7 and (phone.endswith(ex_phone[-7:]) or ex_phone.endswith(phone[-7:]))):
                        return exist, f"matching phone number"

        # 3. Name & Company match
        if new_name and exist_name and new_name == exist_name:
            if new_company and exist_company and new_company == exist_company:
                return exist, f"matching name & company '{exist['full_name']}'"
            elif not new_company and not exist_company:
                return exist, f"matching name '{exist['full_name']}'"

    return None, ""

def update_contact(user_id: int, contact_id: int, contact: Dict[str, Any]) -> bool:
    """Updates an existing contact record with new information."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE contacts 
        SET full_name = ?,
            job_title = ?,
            company = ?,
            phones = ?,
            emails = ?,
            website = ?,
            address = ?,
            notes = ?
        WHERE user_id = ? AND id = ?
    """, (
        contact.get("full_name") or "Unknown Contact",
        contact.get("job_title", ""),
        contact.get("company", ""),
        ", ".join(contact.get("phones", [])) if isinstance(contact.get("phones"), list) else contact.get("phones", ""),
        ", ".join(contact.get("emails", [])) if isinstance(contact.get("emails"), list) else contact.get("emails", ""),
        contact.get("website", ""),
        contact.get("address", ""),
        contact.get("notes", ""),
        user_id,
        contact_id
    ))
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    return affected > 0
