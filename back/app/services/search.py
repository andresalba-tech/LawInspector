from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from app.config import DB_PATH
from app.db.database import get_connection


def _build_safe_fts_query(raw_query: str) -> str:
    """Convierte la consulta del usuario en una expresión FTS5 segura (frases exactas + tokens)."""
    q = raw_query.strip()
    if not q:
        return ""

    # Respetar frases entre comillas dobles si existen; escapar tokens sueltos con comillas
    parts: list[str] = []
    for match in re.finditer(r'"([^"]+)"|(\S+)', q):
        phrase = match.group(1)
        token = match.group(2)
        if phrase:
            cleaned = phrase.replace('"', " ").strip()
            if cleaned:
                parts.append(f'"{cleaned}"')
        elif token:
            cleaned = token.replace('"', " ").strip()
            if cleaned:
                parts.append(f'"{cleaned}"')
    return " AND ".join(parts)


def search_literal(
    query: str,
    case_id: str = "extincion-dominio-01",
    scope: str = "all",
    location_id: Optional[int] = None,
    limit: int = 30,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    fts_expr = _build_safe_fts_query(query)
    if not fts_expr:
        return {"query": query, "scope": scope, "totalMatches": 0, "matches": []}

    with get_connection(db_path) as conn:
        sql = """
            SELECT
                l.id AS location_id,
                l.case_id,
                c.name AS case_name,
                c.radicado AS case_radicado,
                l.relative_path,
                l.file_name,
                l.extension,
                l.instance_name,
                l.cuaderno_name,
                f.blob_sha256,
                f.page_number,
                f.version_id,
                f.line_number,
                f.text AS matched_line,
                v.version_label,
                p.folio_label,
                b.page_count,
                bm25(lines_fts) AS rank_score
            FROM lines_fts f
            JOIN file_locations l
              ON l.blob_sha256 = f.blob_sha256
             AND l.missing_on_disk = 0
            JOIN cases c ON c.id = l.case_id
            JOIN transcription_versions v ON v.id = f.version_id
            JOIN pages p ON p.id = v.page_id
            LEFT JOIN file_blobs b ON b.sha256 = l.blob_sha256
            WHERE lines_fts MATCH ?
        """
        params: list[Any] = [fts_expr]

        if case_id and case_id.upper() != "ALL":
            sql += " AND l.case_id = ?"
            params.append(case_id)

        if location_id is not None:
            sql += " AND l.id = ?"
            params.append(location_id)
        elif scope and scope != "all":
            sql += " AND (l.instance_name = ? OR l.cuaderno_name = ?)"
            params.extend([scope, scope])

        sql += " ORDER BY rank_score ASC, l.relative_path ASC, f.page_number ASC, f.line_number ASC LIMIT ?"
        params.append(limit)

        rows = conn.execute(sql, params).fetchall()

        matches: list[dict[str, Any]] = []
        for r in rows:
            ctx_rows = conn.execute(
                """
                SELECT line_number, text, timestamp_start, timestamp_end
                FROM transcription_lines
                WHERE version_id = ? AND line_number BETWEEN ? AND ?
                ORDER BY line_number ASC
                """,
                (r["version_id"], max(1, r["line_number"] - 1), r["line_number"] + 1),
            ).fetchall()

            is_srt = r["extension"].lower() == ".srt"
            display_path = r["relative_path"]
            if is_srt:
                paired = conn.execute(
                    "SELECT relative_path FROM file_locations WHERE case_id = ? AND paired_srt_path = ? LIMIT 1",
                    (r["case_id"], r["relative_path"]),
                ).fetchone()
                if paired:
                    display_path = paired["relative_path"]

            ts_start = None
            ts_end = None
            for cr in ctx_rows:
                if cr["line_number"] == r["line_number"]:
                    ts_start = cr["timestamp_start"]
                    ts_end = cr["timestamp_end"]

            matches.append(
                {
                    "locationId": r["location_id"],
                    "caseId": r["case_id"],
                    "caseName": r["case_name"],
                    "caseRadicado": r["case_radicado"],
                    "relativePath": display_path,
                    "sourcePath": r["relative_path"],
                    "fileName": r["file_name"],
                    "fileType": "video" if is_srt else "pdf",
                    "instanceName": r["instance_name"],
                    "cuadernoName": r["cuaderno_name"],
                    "page": r["page_number"],
                    "totalPages": r["page_count"] or 1,
                    "lineNumber": r["line_number"],
                    "lineStart": ctx_rows[0]["line_number"] if ctx_rows else r["line_number"],
                    "lineEnd": ctx_rows[-1]["line_number"] if ctx_rows else r["line_number"],
                    "versionId": r["version_id"],
                    "transcriptionVersion": r["version_label"],
                    "folio": r["folio_label"],
                    "timestampStart": ts_start,
                    "timestampEnd": ts_end,
                    "matchedLine": r["matched_line"],
                    "context": [
                        {
                            "number": cr["line_number"],
                            "text": f"[{cr['timestamp_start']}] {cr['text']}" if cr["timestamp_start"] else cr["text"],
                        }
                        for cr in ctx_rows
                    ],
                }
            )

        return {
            "query": query,
            "scope": scope,
            "totalMatches": len(matches),
            "matches": matches,
        }
