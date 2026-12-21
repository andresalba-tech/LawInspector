from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.config import DB_PATH
from app.db.database import get_connection
from app.services.inventory import scan_expediente


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def slugify_case_id(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-")
    return slug[:60] or "expediente"


def list_cases(db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                c.id,
                c.name,
                c.radicado,
                c.root_path,
                c.created_at,
                c.last_scanned_at,
                (SELECT COUNT(*) FROM file_locations l
                 WHERE l.case_id = c.id AND l.missing_on_disk = 0 AND l.is_empty_dir = 0) AS total_files,
                (SELECT COUNT(*) FROM file_locations l
                 WHERE l.case_id = c.id AND l.missing_on_disk = 0 AND l.extension = '.pdf') AS pdf_count,
                (SELECT COUNT(DISTINCT p.id) FROM pages p
                 JOIN file_locations l ON l.blob_sha256 = p.blob_sha256
                 WHERE l.case_id = c.id AND l.missing_on_disk = 0 AND l.extension = '.pdf'
                   AND p.status IN ('extracted_text', 'ocr_done')) AS readable_pages,
                (SELECT COUNT(DISTINCT p.id) FROM pages p
                 JOIN file_locations l ON l.blob_sha256 = p.blob_sha256
                 WHERE l.case_id = c.id AND l.missing_on_disk = 0 AND l.extension = '.pdf'
                   AND p.status = 'pending_ocr') AS pending_ocr_pages
            FROM cases c
            ORDER BY c.created_at ASC
            """
        ).fetchall()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "radicado": r["radicado"],
                "rootPath": r["root_path"],
                "createdAt": r["created_at"],
                "lastScannedAt": r["last_scanned_at"],
                "totalFiles": r["total_files"] or 0,
                "pdfCount": r["pdf_count"] or 0,
                "readablePages": r["readable_pages"] or 0,
                "pendingOcrPages": r["pending_ocr_pages"] or 0,
            }
            for r in rows
        ]


def import_case_folder(
    *,
    name: str,
    root_path: str,
    radicado: Optional[str] = None,
    case_id: Optional[str] = None,
    scan_now: bool = True,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    folder = Path(root_path).resolve()
    if not folder.exists() or not folder.is_dir():
        raise FileNotFoundError(f"La carpeta no existe: {folder}")

    cid = (case_id or slugify_case_id(name)).strip()
    now_iso = _utc_now()

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO cases (id, name, radicado, root_path, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                radicado = COALESCE(excluded.radicado, cases.radicado),
                root_path = excluded.root_path
            """,
            (cid, name.strip(), radicado.strip() if radicado else None, str(folder), now_iso),
        )

    inventory = None
    if scan_now:
        inventory = scan_expediente(
            case_id=cid,
            case_name=name.strip(),
            source_dir=folder,
            db_path=db_path,
        )

    all_cases = list_cases(db_path=db_path)
    created_case = next((c for c in all_cases if c["id"] == cid), None)
    return {"case": created_case, "inventory": inventory}
