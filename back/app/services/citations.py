from __future__ import annotations

import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.config import DB_PATH
from app.db.database import get_connection


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_for_match(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    no_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = no_accents.lower()
    return re.sub(r"\s+", " ", lowered).strip()


def verify_span_deterministically(
    conn: sqlite3.Connection,
    version_id: int,
    line_start: int,
    line_end: int,
    quoted_text: Optional[str] = None,
) -> tuple[bool, str, list[sqlite3.Row]]:
    """Comprobación determinista: verifica existencia del tramo y coincidencia literal."""
    if line_start < 1 or line_end < line_start:
        return False, "", []

    span_rows = conn.execute(
        """
        SELECT line_number, text, timestamp_start, timestamp_end
        FROM transcription_lines
        WHERE version_id = ? AND line_number BETWEEN ? AND ?
        ORDER BY line_number ASC
        """,
        (version_id, line_start, line_end),
    ).fetchall()

    expected_count = line_end - line_start + 1
    if len(span_rows) != expected_count:
        return False, "", span_rows

    literal_span = " ".join(row["text"] for row in span_rows).strip()
    if not quoted_text:
        return True, literal_span, span_rows

    norm_span = _normalize_for_match(literal_span)
    norm_quote = _normalize_for_match(quoted_text)
    is_valid = bool(norm_quote) and norm_quote in norm_span
    return is_valid, literal_span, span_rows


def _build_resolved_payload(
    conn: sqlite3.Connection,
    citation_id: str,
    loc: sqlite3.Row,
    ver: sqlite3.Row,
    page: sqlite3.Row,
    line_start: int,
    line_end: int,
    quoted_text: str,
    verified: bool,
    speaker: Optional[str],
    source_role: Optional[str],
) -> dict[str, Any]:
    all_lines = conn.execute(
        """
        SELECT line_number, text, timestamp_start, timestamp_end
        FROM transcription_lines
        WHERE version_id = ?
        ORDER BY line_number ASC
        """,
        (ver["id"],),
    ).fetchall()

    is_srt = loc["extension"].lower() == ".srt"
    display_path = loc["relative_path"]
    file_type = "video" if is_srt else "pdf"

    # Si es .srt, buscar el .mp4 emparejado para mostrar el contexto audiovisual
    if is_srt:
        paired_video = conn.execute(
            "SELECT relative_path FROM file_locations WHERE case_id = ? AND paired_srt_path = ? LIMIT 1",
            (loc["case_id"], loc["relative_path"]),
        ).fetchone()
        if paired_video:
            display_path = paired_video["relative_path"]

    ts_start = None
    ts_end = None
    for row in all_lines:
        if row["line_number"] == line_start:
            ts_start = row["timestamp_start"]
        if row["line_number"] == line_end:
            ts_end = row["timestamp_end"]

    # Ventana legible para transcripciones largas (.srt) o página completa para PDF
    if is_srt and len(all_lines) > 60:
        win_start = max(1, line_start - 15)
        win_end = line_end + 15
        visible_lines = [r for r in all_lines if win_start <= r["line_number"] <= win_end]
    else:
        visible_lines = all_lines

    page_lines = [
        {
            "number": r["line_number"],
            "text": f"[{r['timestamp_start']}] {r['text']}" if r["timestamp_start"] else r["text"],
        }
        for r in visible_lines
    ]

    blob = conn.execute(
        "SELECT page_count FROM file_blobs WHERE sha256 = ?",
        (loc["blob_sha256"],),
    ).fetchone()
    case_row = conn.execute(
        "SELECT name, radicado FROM cases WHERE id = ?",
        (loc["case_id"],),
    ).fetchone()

    return {
        "id": citation_id,
        "caseId": loc["case_id"],
        "caseName": case_row["name"] if case_row else loc["case_id"],
        "caseRadicado": case_row["radicado"] if case_row else None,
        "documentId": str(loc["id"]),
        "locationId": loc["id"],
        "relativePath": display_path,
        "sourcePath": loc["relative_path"],
        "fileType": file_type,
        "page": page["page_number"],
        "totalPages": blob["page_count"] if blob and blob["page_count"] else 1,
        "folio": page["folio_label"] or ("Subtítulo automático" if is_srt else None),
        "lineStart": line_start,
        "lineEnd": line_end,
        "timestampStart": ts_start,
        "timestampEnd": ts_end,
        "versionId": ver["id"],
        "transcriptionVersion": ver["version_label"],
        "isActiveVersion": bool(ver["is_active"]),
        "verified": verified,
        "speaker": speaker or ("Declaración virtual (verificar audio original)" if is_srt else "Texto extraído del documento"),
        "sourceRole": source_role or ("Transcripción automática .srt" if is_srt else "Pasaje literal verificado"),
        "quote": quoted_text,
        "pageLines": page_lines,
    }


def create_citation(
    location_id: int,
    page_number: int,
    line_start: int,
    line_end: int,
    version_id: Optional[int] = None,
    quoted_text: Optional[str] = None,
    speaker: Optional[str] = None,
    source_role: Optional[str] = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    with get_connection(db_path) as conn:
        loc = conn.execute("SELECT * FROM file_locations WHERE id = ?", (location_id,)).fetchone()
        if loc is None or not loc["blob_sha256"]:
            raise ValueError(f"Ubicación inválida: {location_id}")

        page = conn.execute(
            "SELECT * FROM pages WHERE blob_sha256 = ? AND page_number = ?",
            (loc["blob_sha256"], page_number),
        ).fetchone()
        if page is None:
            raise ValueError(f"La página {page_number} aún no ha sido extraída para {loc['relative_path']}.")

        target_ver_id = version_id or page["active_version_id"]
        ver = conn.execute(
            "SELECT * FROM transcription_versions WHERE id = ? AND page_id = ?",
            (target_ver_id, page["id"]),
        ).fetchone()
        if ver is None:
            raise ValueError(f"Versión de transcripción no encontrada: {target_ver_id}")

        verified, literal_span, _ = verify_span_deterministically(
            conn, ver["id"], line_start, line_end, quoted_text
        )
        final_quote = quoted_text.strip() if quoted_text else literal_span
        if not final_quote:
            raise ValueError("El tramo de líneas indicado no contiene texto.")

        citation_id = f"cit-{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO citations (
                id, case_id, location_id, version_id, page_number, line_start,
                line_end, quoted_text, verified, speaker, source_role, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                citation_id,
                loc["case_id"],
                loc["id"],
                ver["id"],
                page_number,
                line_start,
                line_end,
                final_quote,
                1 if verified else 0,
                speaker,
                source_role,
                _utc_now(),
            ),
        )

        return _build_resolved_payload(
            conn=conn,
            citation_id=citation_id,
            loc=loc,
            ver=ver,
            page=page,
            line_start=line_start,
            line_end=line_end,
            quoted_text=final_quote,
            verified=verified,
            speaker=speaker,
            source_role=source_role,
        )


def resolve_citation(citation_id: str, db_path: Path = DB_PATH) -> dict[str, Any]:
    with get_connection(db_path) as conn:
        cit = conn.execute("SELECT * FROM citations WHERE id = ?", (citation_id,)).fetchone()
        if cit is None:
            raise KeyError(f"Cita no encontrada: {citation_id}")

        loc = conn.execute("SELECT * FROM file_locations WHERE id = ?", (cit["location_id"],)).fetchone()
        ver = conn.execute("SELECT * FROM transcription_versions WHERE id = ?", (cit["version_id"],)).fetchone()
        page = conn.execute("SELECT * FROM pages WHERE id = ?", (ver["page_id"],)).fetchone()

        verified, _, _ = verify_span_deterministically(
            conn, ver["id"], cit["line_start"], cit["line_end"], cit["quoted_text"]
        )

        return _build_resolved_payload(
            conn=conn,
            citation_id=cit["id"],
            loc=loc,
            ver=ver,
            page=page,
            line_start=cit["line_start"],
            line_end=cit["line_end"],
            quoted_text=cit["quoted_text"],
            verified=verified,
            speaker=cit["speaker"],
            source_role=cit["source_role"],
        )


def get_page_transcription(
    location_id: int,
    page_number: int,
    version_id: Optional[int] = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    with get_connection(db_path) as conn:
        loc = conn.execute("SELECT * FROM file_locations WHERE id = ?", (location_id,)).fetchone()
        if loc is None or not loc["blob_sha256"]:
            raise ValueError(f"Ubicación inválida: {location_id}")

        blob = conn.execute(
            "SELECT page_count FROM file_blobs WHERE sha256 = ?",
            (loc["blob_sha256"],),
        ).fetchone()

        page = conn.execute(
            "SELECT * FROM pages WHERE blob_sha256 = ? AND page_number = ?",
            (loc["blob_sha256"], page_number),
        ).fetchone()
        if page is None:
            return {
                "locationId": loc["id"],
                "relativePath": loc["relative_path"],
                "fileType": "video" if loc["extension"].lower() == ".srt" else "pdf",
                "page": page_number,
                "totalPages": blob["page_count"] if blob and blob["page_count"] else 1,
                "status": "not_extracted",
                "folio": None,
                "activeVersion": None,
                "versions": [],
                "lines": [],
            }

        versions = conn.execute(
            """
            SELECT id, version_number, version_label, engine, is_active, created_at, note
            FROM transcription_versions
            WHERE page_id = ?
            ORDER BY version_number DESC
            """,
            (page["id"],),
        ).fetchall()

        target_ver_id = version_id or page["active_version_id"]
        selected_ver = next((v for v in versions if v["id"] == target_ver_id), versions[0] if versions else None)

        lines = []
        if selected_ver is not None:
            line_rows = conn.execute(
                """
                SELECT line_number, text, timestamp_start, timestamp_end
                FROM transcription_lines
                WHERE version_id = ?
                ORDER BY line_number ASC
                """,
                (selected_ver["id"],),
            ).fetchall()
            lines = [
                {
                    "number": r["line_number"],
                    "text": f"[{r['timestamp_start']}] {r['text']}" if r["timestamp_start"] else r["text"],
                    "rawText": r["text"],
                    "timestampStart": r["timestamp_start"],
                    "timestampEnd": r["timestamp_end"],
                }
                for r in line_rows
            ]

        return {
            "locationId": loc["id"],
            "relativePath": loc["relative_path"],
            "fileType": "video" if loc["extension"].lower() == ".srt" else "pdf",
            "page": page["page_number"],
            "totalPages": blob["page_count"] if blob and blob["page_count"] else 1,
            "status": page["status"],
            "folio": page["folio_label"],
            "activeVersion": selected_ver["version_label"] if selected_ver else None,
            "versionId": selected_ver["id"] if selected_ver else None,
            "versions": [
                {
                    "id": v["id"],
                    "versionNumber": v["version_number"],
                    "label": v["version_label"],
                    "engine": v["engine"],
                    "isActive": bool(v["is_active"]),
                    "createdAt": v["created_at"],
                    "note": v["note"],
                }
                for v in versions
            ],
            "lines": lines,
        }
