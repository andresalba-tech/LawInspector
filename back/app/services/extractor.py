from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pymupdf

from app.config import DB_PATH, resolve_case_file_path
from app.db.database import get_connection

TEXT_PAGE_MIN_CHARS = 40
FOLIO_RE = re.compile(r"\b(?:folio|fl\.?|fol\.?)\s*(?:no\.?|n°|nro\.?|#)?\s*(\d{1,5})\b", re.IGNORECASE)
SRT_BLOCK_RE = re.compile(
    r"(\d+)\s*\r?\n"
    r"(\d{2}:\d{2}:\d{2}),\d{3}\s*-->\s*(\d{2}:\d{2}:\d{2}),\d{3}\s*\r?\n"
    r"([\s\S]*?)(?=\r?\n\r?\n|\Z)"
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_pdf_page_lines(page: pymupdf.Page) -> list[dict[str, Any]]:
    """Extrae líneas en orden de lectura (arriba→abajo, izq→der) con bbox, sin decodificar imágenes."""
    raw_lines: list[tuple[float, float, str, list[float]]] = []
    # TEXTFLAGS_TEXT evita decodificar bitmaps pesados en PDFs escaneados con capa OCR (~50x más rápido)
    page_dict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans_text = "".join(span.get("text", "") for span in line.get("spans", []))
            cleaned = " ".join(spans_text.split()).strip()
            if not cleaned:
                continue
            bbox = [round(float(v), 2) for v in line.get("bbox", [0, 0, 0, 0])]
            raw_lines.append((bbox[1], bbox[0], cleaned, bbox))

    # Ordenar por banda vertical (~4pt tolerancia) y luego izquierda a derecha
    raw_lines.sort(key=lambda item: (round(item[0] / 4.0), item[1]))

    lines: list[dict[str, Any]] = []
    for idx, (_, _, text, bbox) in enumerate(raw_lines, start=1):
        lines.append(
            {
                "line_number": idx,
                "text": text,
                "timestamp_start": None,
                "timestamp_end": None,
                "bbox_json": json.dumps(bbox),
            }
        )
    return lines


def _detect_folio(lines: list[dict[str, Any]]) -> Optional[str]:
    if not lines:
        return None
    edge_lines = lines[:4] + lines[-3:]
    for line in edge_lines:
        match = FOLIO_RE.search(line["text"])
        if match:
            return f"Folio {match.group(1)}"
    return None


def _parse_srt_lines(file_path: Path) -> list[dict[str, Any]]:
    raw = file_path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    lines: list[dict[str, Any]] = []
    for idx, match in enumerate(SRT_BLOCK_RE.finditer(raw), start=1):
        ts_start = match.group(2)
        ts_end = match.group(3)
        text = " ".join(match.group(4).split()).strip()
        if not text:
            continue
        lines.append(
            {
                "line_number": idx,
                "text": text,
                "timestamp_start": ts_start,
                "timestamp_end": ts_end,
                "bbox_json": None,
            }
        )
    return lines


def _save_page_version(
    conn: sqlite3.Connection,
    blob_sha256: str,
    page_number: int,
    status: str,
    lines: list[dict[str, Any]],
    engine: str,
    version_prefix: str = "v",
    folio_label: Optional[str] = None,
    note: Optional[str] = None,
) -> dict[str, Any]:
    now_iso = _utc_now()
    char_count = sum(len("".join(line["text"].split())) for line in lines)

    existing_page = conn.execute(
        "SELECT id, folio_label FROM pages WHERE blob_sha256 = ? AND page_number = ?",
        (blob_sha256, page_number),
    ).fetchone()

    if existing_page is None:
        cur = conn.execute(
            """
            INSERT INTO pages (blob_sha256, page_number, folio_label, status, char_count, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (blob_sha256, page_number, folio_label, status, char_count, now_iso),
        )
        page_id = cur.lastrowid
        next_ver = 1
    else:
        page_id = existing_page["id"]
        folio_to_keep = folio_label or existing_page["folio_label"]
        row_max = conn.execute(
            "SELECT COALESCE(MAX(version_number), 0) AS max_v FROM transcription_versions WHERE page_id = ?",
            (page_id,),
        ).fetchone()
        next_ver = (row_max["max_v"] or 0) + 1
        conn.execute(
            "UPDATE transcription_versions SET is_active = 0 WHERE page_id = ?",
            (page_id,),
        )
        conn.execute(
            "UPDATE pages SET folio_label = ?, status = ?, char_count = ?, updated_at = ? WHERE id = ?",
            (folio_to_keep, status, char_count, now_iso, page_id),
        )

    version_label = f"{version_prefix}{next_ver}"
    ver_cur = conn.execute(
        """
        INSERT INTO transcription_versions (page_id, version_number, version_label, engine, is_active, created_at, note)
        VALUES (?, ?, ?, ?, 1, ?, ?)
        """,
        (page_id, next_ver, version_label, engine, now_iso, note),
    )
    version_id = ver_cur.lastrowid

    conn.execute(
        "UPDATE pages SET active_version_id = ?, updated_at = ? WHERE id = ?",
        (version_id, now_iso, page_id),
    )

    # Limpiar solo el índice FTS5 activo de esta página; las líneas antiguas siguen intactas en transcription_lines
    conn.execute(
        "DELETE FROM lines_fts WHERE blob_sha256 = ? AND page_number = ?",
        (blob_sha256, page_number),
    )

    if lines:
        conn.executemany(
            """
            INSERT INTO transcription_lines (version_id, line_number, text, timestamp_start, timestamp_end, bbox_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    version_id,
                    line["line_number"],
                    line["text"],
                    line.get("timestamp_start"),
                    line.get("timestamp_end"),
                    line.get("bbox_json"),
                )
                for line in lines
            ],
        )
        conn.executemany(
            """
            INSERT INTO lines_fts (text, blob_sha256, page_number, version_id, line_number)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (line["text"], blob_sha256, page_number, version_id, line["line_number"])
                for line in lines
            ],
        )

    return {
        "pageId": page_id,
        "pageNumber": page_number,
        "versionId": version_id,
        "versionLabel": version_label,
        "lineCount": len(lines),
        "status": status,
    }


def extract_location(
    location_id: int,
    force: bool = False,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Extrae texto página a página (PDF) o por segmentos (.srt) con checkpoint por página."""
    with get_connection(db_path) as conn:
        loc = conn.execute(
            """
            SELECT l.*, c.root_path
            FROM file_locations l
            JOIN cases c ON c.id = l.case_id
            WHERE l.id = ?
            """,
            (location_id,),
        ).fetchone()
        if loc is None:
            raise ValueError(f"Ubicación no encontrada: {location_id}")
        if not loc["blob_sha256"]:
            raise ValueError("El elemento no tiene archivo asociado (p. ej. carpeta vacía).")

        file_path = resolve_case_file_path(loc["root_path"], loc["relative_path"])
        if not file_path.exists():
            raise FileNotFoundError(f"Archivo no encontrado en disco: {file_path}")

        blob_sha = loc["blob_sha256"]
        ext = loc["extension"].lower()

        existing_pages = {
            r["page_number"]: r
            for r in conn.execute(
                "SELECT page_number, status, active_version_id FROM pages WHERE blob_sha256 = ?",
                (blob_sha,),
            ).fetchall()
        }

    extracted_pages = 0
    skipped_pages = 0
    pending_ocr_pages = 0
    total_lines = 0

    if ext == ".pdf":
        with pymupdf.open(file_path) as doc:
            total_pages = len(doc)
            batch_buffer: list[tuple[int, str, list[dict[str, Any]], Optional[str]]] = []

            def _flush_batch() -> None:
                if not batch_buffer:
                    return
                with get_connection(db_path) as conn:
                    for p_num, st, lns, fol in batch_buffer:
                        _save_page_version(
                            conn=conn,
                            blob_sha256=blob_sha,
                            page_number=p_num,
                            status=st,
                            lines=lns,
                            engine="pymupdf",
                            version_prefix="v",
                            folio_label=fol,
                            note=(
                                "Extracción nativa inicial"
                                if st == "extracted_text"
                                else "Página sin texto nativo suficiente; pendiente de OCR"
                            ),
                        )
                batch_buffer.clear()

            for page_idx in range(total_pages):
                page_num = page_idx + 1
                if not force and page_num in existing_pages and existing_pages[page_num]["active_version_id"]:
                    skipped_pages += 1
                    continue

                page = doc[page_idx]
                lines = _extract_pdf_page_lines(page)
                char_count = sum(len("".join(item["text"].split())) for item in lines)
                folio = _detect_folio(lines)

                if char_count >= TEXT_PAGE_MIN_CHARS:
                    status = "extracted_text"
                    extracted_pages += 1
                else:
                    status = "pending_ocr"
                    pending_ocr_pages += 1

                batch_buffer.append((page_num, status, lines, folio))
                total_lines += len(lines)

                # Checkpoint cada 20 páginas (seguro para PDFs gigantes y ~20x más rápido en Windows)
                if len(batch_buffer) >= 20:
                    _flush_batch()

            _flush_batch()

        return {
            "locationId": location_id,
            "relativePath": loc["relative_path"],
            "blobSha256": blob_sha,
            "totalPages": total_pages,
            "extractedPages": extracted_pages,
            "skippedPages": skipped_pages,
            "pendingOcrPages": pending_ocr_pages,
            "totalLines": total_lines,
        }

    if ext == ".srt":
        if not force and 1 in existing_pages and existing_pages[1]["active_version_id"]:
            return {
                "locationId": location_id,
                "relativePath": loc["relative_path"],
                "blobSha256": blob_sha,
                "totalPages": 1,
                "extractedPages": 0,
                "skippedPages": 1,
                "pendingOcrPages": 0,
                "totalLines": 0,
            }

        lines = _parse_srt_lines(file_path)
        with get_connection(db_path) as conn:
            _save_page_version(
                conn=conn,
                blob_sha256=blob_sha,
                page_number=1,
                status="srt_loaded",
                lines=lines,
                engine="srt_parser",
                version_prefix="srt-v",
                note="Subtítulo automático importado desde .srt (sujeto a verificación en video)",
            )
        return {
            "locationId": location_id,
            "relativePath": loc["relative_path"],
            "blobSha256": blob_sha,
            "totalPages": 1,
            "extractedPages": 1,
            "skippedPages": 0,
            "pendingOcrPages": 0,
            "totalLines": len(lines),
        }

    raise ValueError(f"Extractor aún no soporta la extensión '{ext}'.")


def create_transcription_revision(
    location_id: int,
    page_number: int,
    lines_text: list[str],
    engine: str = "manual_correction",
    note: Optional[str] = "Corrección de transcripción / OCR",
    folio_label: Optional[str] = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Crea una nueva versión (v2, v3...) conservando intactas las versiones previas y sus citas."""
    with get_connection(db_path) as conn:
        loc = conn.execute(
            "SELECT blob_sha256, extension FROM file_locations WHERE id = ?",
            (location_id,),
        ).fetchone()
        if loc is None or not loc["blob_sha256"]:
            raise ValueError(f"Ubicación sin archivo válido: {location_id}")

        structured_lines = [
            {
                "line_number": idx,
                "text": " ".join(text.split()).strip(),
                "timestamp_start": None,
                "timestamp_end": None,
                "bbox_json": None,
            }
            for idx, text in enumerate(lines_text, start=1)
            if text.strip()
        ]

        version_prefix = "srt-v" if loc["extension"].lower() == ".srt" else "v"
        status = "ocr_done" if engine != "manual_correction" else "extracted_text"
        return _save_page_version(
            conn=conn,
            blob_sha256=loc["blob_sha256"],
            page_number=page_number,
            status=status,
            lines=structured_lines,
            engine=engine,
            version_prefix=version_prefix,
            folio_label=folio_label,
            note=note,
        )


def extract_pilot_documents(
    case_id: str = "extincion-dominio-01",
    force: bool = False,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Extrae el conjunto piloto: 121Sentencia.pdf, C08TribunalApelacionSentencia y los 12 .srt."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, relative_path, extension
            FROM file_locations
            WHERE case_id = ? AND missing_on_disk = 0 AND is_empty_dir = 0
              AND (
                lower(file_name) = '121sentencia.pdf'
                OR cuaderno_name = 'C08TribunalApelacionSentencia'
                OR extension = '.srt'
              )
            ORDER BY relative_path ASC
            """,
            (case_id,),
        ).fetchall()

    results = []
    total_extracted = 0
    total_pending_ocr = 0
    total_lines = 0

    for row in rows:
        res = extract_location(row["id"], force=force, db_path=db_path)
        results.append(res)
        total_extracted += res["extractedPages"]
        total_pending_ocr += res["pendingOcrPages"]
        total_lines += res["totalLines"]

    return {
        "caseId": case_id,
        "documentsProcessed": len(results),
        "extractedPages": total_extracted,
        "pendingOcrPages": total_pending_ocr,
        "totalLines": total_lines,
        "documents": results,
    }
