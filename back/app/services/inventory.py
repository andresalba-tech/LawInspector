from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import openpyxl
import pymupdf

from app.config import DB_PATH, DEFAULT_SOURCE_DIR
from app.db.database import get_connection

TEXT_PAGE_MIN_CHARS = 40
HASH_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MB chunks for fast streaming SHA-256
SRT_TIME_RE = re.compile(r"\d{2}:\d{2}:\d{2},\d{3}\s*-->\s*\d{2}:\d{2}:\d{2},\d{3}")
URL_LINE_RE = re.compile(r"^\s*URL\s*=\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _compute_sha256(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(HASH_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _extract_hierarchy(rel_path: str) -> tuple[str, Optional[str], Optional[str]]:
    parts = rel_path.split("/")
    folder_path = "/".join(parts[:-1]) if len(parts) > 1 else ""
    instance_name = parts[0] if len(parts) > 1 else "Raíz"
    cuaderno_name = parts[1] if len(parts) > 2 else instance_name
    return folder_path, instance_name, cuaderno_name


def _inspect_pdf(file_path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "page_count": 0,
        "text_pages": 0,
        "scanned_pages": 0,
        "needs_ocr": 0,
        "pdf_valid": 0,
        "inspection_error": None,
    }
    try:
        with pymupdf.open(file_path) as doc:
            page_count = len(doc)
            text_pages = 0
            scanned_pages = 0
            for page in doc:
                raw = page.get_text("text") or ""
                non_ws = len("".join(raw.split()))
                if non_ws >= TEXT_PAGE_MIN_CHARS:
                    text_pages += 1
                else:
                    scanned_pages += 1
            result["page_count"] = page_count
            result["text_pages"] = text_pages
            result["scanned_pages"] = scanned_pages
            result["needs_ocr"] = 1 if scanned_pages > 0 else 0
            result["pdf_valid"] = 1
    except Exception as exc:
        result["inspection_error"] = f"{type(exc).__name__}: {exc}"
    return result


def _inspect_srt(file_path: Path) -> dict[str, Any]:
    try:
        raw = file_path.read_text(encoding="utf-8", errors="replace")
        matches = SRT_TIME_RE.findall(raw)
        return {"srt_segments": len(matches), "inspection_error": None}
    except Exception as exc:
        return {"srt_segments": 0, "inspection_error": f"{type(exc).__name__}: {exc}"}


def _inspect_url(file_path: Path) -> dict[str, Any]:
    try:
        raw = file_path.read_text(encoding="utf-8", errors="replace")
        m = URL_LINE_RE.search(raw)
        return {"url_target": m.group(1).strip() if m else None, "inspection_error": None}
    except Exception as exc:
        return {"url_target": None, "inspection_error": f"{type(exc).__name__}: {exc}"}


def _clean_cell(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    text = str(value).strip()
    return text if text else None


def _parse_xlsm_entries(file_path: Path) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Lee índices electrónicos judiciales (.xlsm) en modo solo lectura sin ejecutar macros."""
    entries: list[dict[str, Any]] = []
    try:
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        try:
            ws = wb.active
            header_map: dict[str, int] = {}
            header_row_idx: Optional[int] = None

            for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                cells = [(_clean_cell(c) or "").lower() for c in row]
                if header_row_idx is None:
                    joined = " | ".join(cells)
                    if "nombre" in joined and ("documento" in joined or "archivo" in joined or "página" in joined or "pagina" in joined):
                        header_row_idx = row_idx
                        for col_idx, cell_text in enumerate(cells):
                            if "nombre" in cell_text and "document_name" not in header_map:
                                header_map["document_name"] = col_idx
                            elif "creaci" in cell_text:
                                header_map["creation_date"] = col_idx
                            elif "incorpor" in cell_text:
                                header_map["incorporation_date"] = col_idx
                            elif "orden" in cell_text:
                                header_map["order_num"] = col_idx
                            elif ("número" in cell_text or "numero" in cell_text) and ("págin" in cell_text or "pagin" in cell_text):
                                header_map["page_count"] = col_idx
                            elif "inicio" in cell_text:
                                header_map["folio_start"] = col_idx
                            elif "fin" in cell_text and "folio_end" not in header_map:
                                header_map["folio_end"] = col_idx
                            elif "formato" in cell_text:
                                header_map["format_label"] = col_idx
                            elif "tama" in cell_text:
                                header_map["size_label"] = col_idx
                            elif "origen" in cell_text:
                                header_map["origin_label"] = col_idx
                            elif "observa" in cell_text:
                                header_map["observation"] = col_idx
                    continue

                def _get(field: str) -> Optional[str]:
                    idx = header_map.get(field)
                    if idx is None or idx >= len(row):
                        return None
                    return _clean_cell(row[idx])

                doc_name = _get("document_name")
                if not doc_name:
                    continue

                entries.append(
                    {
                        "row_number": row_idx,
                        "document_name": doc_name,
                        "creation_date": _get("creation_date"),
                        "incorporation_date": _get("incorporation_date"),
                        "order_num": _get("order_num"),
                        "page_count": _get("page_count"),
                        "folio_start": _get("folio_start"),
                        "folio_end": _get("folio_end"),
                        "format_label": _get("format_label"),
                        "size_label": _get("size_label"),
                        "origin_label": _get("origin_label"),
                        "observation": _get("observation"),
                    }
                )
        finally:
            wb.close()
        return entries, None
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"


def _status_and_note(
    ext: str,
    size_bytes: int,
    blob: sqlite3.Row | dict[str, Any],
    paired_srt: Optional[str],
    folder_has_pdfs: bool,
) -> tuple[str, str]:
    size_mb = size_bytes / (1024 * 1024)
    err = blob["inspection_error"]
    if err:
        return "error", f"Error de lectura: {err}"

    if ext == ".pdf":
        if not blob["pdf_valid"]:
            return "error", "Archivo PDF ilegible o corrupto."
        page_count = blob["page_count"] or 0
        text_pages = blob["text_pages"] or 0
        scanned_pages = blob["scanned_pages"] or 0
        large_hint = " PDF monolítico grande (>150 MB): procesar con checkpoint por página." if size_mb >= 150 else ""
        if scanned_pages == 0:
            return "texto_nativo", f"PDF con texto extraíble en {text_pages}/{page_count} págs.{large_hint}"
        if text_pages == 0:
            return "pendiente_ocr", f"PDF escaneado: requiere OCR en {scanned_pages}/{page_count} págs.{large_hint}"
        return (
            "mixto_ocr",
            f"PDF mixto: {text_pages} págs con texto nativo y {scanned_pages} págs pendientes de OCR.{large_hint}",
        )

    if ext == ".mp4":
        if paired_srt:
            return (
                "video_con_srt",
                f"Video de audiencia con subtítulo emparejado ({Path(paired_srt).name}); transcripción automática sujeta a verificación.",
            )
        return "video_sin_srt", "Video sin subtítulo .srt emparejado en la misma carpeta."

    if ext == ".srt":
        segs = blob["srt_segments"] or 0
        return "subtitulo_srt", f"Subtítulo con {segs} bloques con marca de tiempo (transcripción automática)."

    if ext == ".xlsm":
        count = blob["xlsm_entries"] or 0
        return "indice_xlsm", f"Índice electrónico judicial leído en solo lectura ({count} actuaciones listadas)."

    if ext == ".url":
        target = blob["url_target"] or "URL no detectada"
        suffix = " (carpeta ya contiene PDFs descargados)." if folder_has_pdfs else " (contenido externo pendiente de descarga)."
        return "acceso_url", f"Acceso directo externo{suffix} Destino: {target[:90]}"

    return "pendiente_soporte", f"Formato {ext or 'sin extensión'} registrado; pendiente de extractor."


def _human_status(status_code: str) -> str:
    mapping = {
        "texto_nativo": "Listo (texto nativo)",
        "ocr_completado": "Listo (OCR completado)",
        "ocr_parcial_ilegible": "Listo (con págs en blanco/ilegibles)",
        "pendiente_ocr": "Pendiente OCR",
        "mixto_ocr": "Parcial (OCR mixto)",
        "video_con_srt": "Parcial (video + .srt)",
        "video_sin_srt": "Pendiente transcripción",
        "subtitulo_srt": "Listo (subtítulo .srt)",
        "indice_xlsm": "Listo (índice .xlsm)",
        "acceso_url": "Enlace .url",
        "carpeta_vacia": "Vacía / verificar",
        "pendiente_soporte": "Formato sin soporte",
        "error": "Error de lectura",
    }
    return mapping.get(status_code, status_code)


def _format_label(ext: str, is_empty_dir: bool, paired_srt: Optional[str]) -> str:
    if is_empty_dir:
        return "Carpeta"
    if ext == ".mp4" and paired_srt:
        return "MP4 + SRT"
    return ext.lstrip(".").upper() if ext else "OTRO"


def _pages_label(ext: str, is_empty_dir: bool, row: sqlite3.Row) -> str:
    if is_empty_dir:
        return "0 archivos"
    if ext == ".pdf":
        pc = row["page_count"]
        tp = row["text_pages"] or 0
        sp = row["scanned_pages"] or 0
        if pc is None:
            return "Sin conteo"
        if sp == 0:
            return f"{pc} págs (100% texto)"
        if tp == 0:
            return f"{pc} págs (0 texto / {sp} OCR)"
        return f"{pc} págs ({tp} texto / {sp} OCR)"
    if ext == ".srt":
        return f"{row['srt_segments'] or 0} bloques tiempo"
    if ext == ".xlsm":
        return f"{row['xlsm_entries'] or 0} filas índice"
    if ext == ".mp4":
        return "Subtítulo .srt listo" if row["paired_srt_path"] else "Sin subtítulo"
    if ext == ".url":
        return "Acceso directo"
    return "—"


def scan_expediente(
    case_id: str = "extincion-dominio-01",
    case_name: str = "Expediente Extinción de Dominio",
    source_dir: Optional[Path] = None,
    force_rehash: bool = False,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    root = (source_dir or DEFAULT_SOURCE_DIR).resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"La carpeta del expediente no existe: {root}")

    started_at = _utc_now()

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO cases (id, name, root_path, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET name = excluded.name, root_path = excluded.root_path
            """,
            (case_id, case_name, str(root), started_at),
        )
        run_cursor = conn.execute(
            "INSERT INTO scan_runs (case_id, started_at, status) VALUES (?, ?, 'running')",
            (case_id, started_at),
        )
        scan_run_id = run_cursor.lastrowid

        # Cargar caché previo de ubicaciones para evitar re-hashear archivos grandes sin cambios
        existing_locs = {
            r["relative_path"]: r
            for r in conn.execute(
                "SELECT relative_path, size_bytes, file_mtime, blob_sha256 FROM file_locations WHERE case_id = ?",
                (case_id,),
            ).fetchall()
        }

        # Marcar todas las ubicaciones actuales como ausentes; las encontradas se reactivan
        conn.execute("UPDATE file_locations SET missing_on_disk = 1 WHERE case_id = ?", (case_id,))
        conn.execute("DELETE FROM judicial_index_entries WHERE case_id = ?", (case_id,))

        # Pre-escanear árboles para detectar emparejamiento .mp4 <-> .srt y carpetas con PDFs
        srt_by_dir_stem: dict[tuple[str, str], str] = {}
        folders_with_pdfs: set[str] = set()
        discovered_files: list[Path] = []
        empty_dirs: list[Path] = []

        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            filenames.sort()
            current_dir = Path(dirpath)
            if not dirnames and not filenames and current_dir != root:
                empty_dirs.append(current_dir)
                continue
            for fn in filenames:
                fp = current_dir / fn
                discovered_files.append(fp)
                ext = fp.suffix.lower()
                if ext == ".srt":
                    srt_by_dir_stem[(str(current_dir), fp.stem.lower())] = _normalize_rel(fp, root)
                elif ext == ".pdf":
                    folders_with_pdfs.add(str(current_dir))

        now_iso = _utc_now()

        for fp in discovered_files:
            rel_path = _normalize_rel(fp, root)
            folder_path, instance_name, cuaderno_name = _extract_hierarchy(rel_path)
            ext = fp.suffix.lower()
            stat = fp.stat()
            size_bytes = stat.st_size
            file_mtime = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()

            prev = existing_locs.get(rel_path)
            if (
                not force_rehash
                and prev is not None
                and prev["size_bytes"] == size_bytes
                and prev["file_mtime"] == file_mtime
                and prev["blob_sha256"]
            ):
                sha256 = prev["blob_sha256"]
            else:
                sha256 = _compute_sha256(fp)

            blob_row = conn.execute("SELECT * FROM file_blobs WHERE sha256 = ?", (sha256,)).fetchone()
            xlsm_entries_to_insert: list[dict[str, Any]] = []

            if blob_row is None:
                mime_type, _ = mimetypes.guess_type(fp.name)
                blob_data: dict[str, Any] = {
                    "sha256": sha256,
                    "size_bytes": size_bytes,
                    "extension": ext,
                    "mime_type": mime_type,
                    "page_count": None,
                    "text_pages": None,
                    "scanned_pages": None,
                    "needs_ocr": 0,
                    "pdf_valid": None,
                    "srt_segments": None,
                    "xlsm_entries": None,
                    "url_target": None,
                    "inspection_error": None,
                    "first_seen_at": now_iso,
                }
                if ext == ".pdf":
                    blob_data.update(_inspect_pdf(fp))
                elif ext == ".srt":
                    blob_data.update(_inspect_srt(fp))
                elif ext == ".url":
                    blob_data.update(_inspect_url(fp))
                elif ext == ".xlsm":
                    entries, err = _parse_xlsm_entries(fp)
                    blob_data["xlsm_entries"] = len(entries)
                    blob_data["inspection_error"] = err
                    xlsm_entries_to_insert = entries

                conn.execute(
                    """
                    INSERT INTO file_blobs (
                        sha256, size_bytes, extension, mime_type, page_count, text_pages,
                        scanned_pages, needs_ocr, pdf_valid, srt_segments, xlsm_entries,
                        url_target, inspection_error, first_seen_at
                    ) VALUES (
                        :sha256, :size_bytes, :extension, :mime_type, :page_count, :text_pages,
                        :scanned_pages, :needs_ocr, :pdf_valid, :srt_segments, :xlsm_entries,
                        :url_target, :inspection_error, :first_seen_at
                    )
                    """,
                    blob_data,
                )
                blob_row = conn.execute("SELECT * FROM file_blobs WHERE sha256 = ?", (sha256,)).fetchone()
            elif ext == ".xlsm":
                # Re-poblar filas de índice judicial para este archivo en cada escaneo
                xlsm_entries_to_insert, _ = _parse_xlsm_entries(fp)

            if xlsm_entries_to_insert:
                conn.executemany(
                    """
                    INSERT INTO judicial_index_entries (
                        case_id, source_xlsm_path, row_number, document_name, creation_date,
                        incorporation_date, order_num, page_count, folio_start, folio_end,
                        format_label, size_label, origin_label, observation
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            case_id,
                            rel_path,
                            e["row_number"],
                            e["document_name"],
                            e["creation_date"],
                            e["incorporation_date"],
                            e["order_num"],
                            e["page_count"],
                            e["folio_start"],
                            e["folio_end"],
                            e["format_label"],
                            e["size_label"],
                            e["origin_label"],
                            e["observation"],
                        )
                        for e in xlsm_entries_to_insert
                    ],
                )

            paired_srt = srt_by_dir_stem.get((str(fp.parent), fp.stem.lower())) if ext == ".mp4" else None
            folder_has_pdfs = str(fp.parent) in folders_with_pdfs
            status_code, note = _status_and_note(ext, size_bytes, blob_row, paired_srt, folder_has_pdfs)

            conn.execute(
                """
                INSERT INTO file_locations (
                    case_id, relative_path, folder_path, instance_name, cuaderno_name,
                    file_name, extension, size_bytes, file_mtime, blob_sha256,
                    is_empty_dir, paired_srt_path, status, note, missing_on_disk, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, 0, ?)
                ON CONFLICT(case_id, relative_path) DO UPDATE SET
                    folder_path = excluded.folder_path,
                    instance_name = excluded.instance_name,
                    cuaderno_name = excluded.cuaderno_name,
                    file_name = excluded.file_name,
                    extension = excluded.extension,
                    size_bytes = excluded.size_bytes,
                    file_mtime = excluded.file_mtime,
                    blob_sha256 = excluded.blob_sha256,
                    is_empty_dir = 0,
                    paired_srt_path = excluded.paired_srt_path,
                    status = excluded.status,
                    note = excluded.note,
                    missing_on_disk = 0,
                    updated_at = excluded.updated_at
                """,
                (
                    case_id,
                    rel_path,
                    folder_path,
                    instance_name,
                    cuaderno_name,
                    fp.name,
                    ext,
                    size_bytes,
                    file_mtime,
                    sha256,
                    paired_srt,
                    status_code,
                    note,
                    now_iso,
                ),
            )

        # Registrar carpetas vacías explícitamente (visibilidad de cobertura)
        for empty_dir in empty_dirs:
            rel_path = _normalize_rel(empty_dir, root)
            folder_path, instance_name, cuaderno_name = _extract_hierarchy(rel_path)
            conn.execute(
                """
                INSERT INTO file_locations (
                    case_id, relative_path, folder_path, instance_name, cuaderno_name,
                    file_name, extension, size_bytes, file_mtime, blob_sha256,
                    is_empty_dir, paired_srt_path, status, note, missing_on_disk, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '', 0, NULL, NULL, 1, NULL, 'carpeta_vacia',
                          'Carpeta vacía en la descarga local; verificar en OneDrive original.', 0, ?)
                ON CONFLICT(case_id, relative_path) DO UPDATE SET
                    status = 'carpeta_vacia',
                    missing_on_disk = 0,
                    updated_at = excluded.updated_at
                """,
                (case_id, rel_path, folder_path, instance_name, cuaderno_name, f"{empty_dir.name} (carpeta vacía)", now_iso),
            )

        finished_at = _utc_now()
        stats = conn.execute(
            """
            SELECT
                COUNT(*) AS total_locs,
                COUNT(DISTINCT blob_sha256) AS unique_blobs,
                COALESCE(SUM(CASE WHEN l.extension = '.pdf' THEN b.page_count ELSE 0 END), 0) AS total_pages,
                COALESCE(SUM(CASE WHEN l.extension = '.pdf' THEN b.scanned_pages ELSE 0 END), 0) AS scanned_pages
            FROM file_locations l
            LEFT JOIN file_blobs b ON b.sha256 = l.blob_sha256
            WHERE l.case_id = ? AND l.missing_on_disk = 0 AND l.is_empty_dir = 0
            """,
            (case_id,),
        ).fetchone()

        conn.execute(
            "UPDATE cases SET last_scanned_at = ? WHERE id = ?",
            (finished_at, case_id),
        )
        conn.execute(
            """
            UPDATE scan_runs
            SET finished_at = ?, status = 'completed', total_locations = ?,
                unique_blobs = ?, total_pages = ?, scanned_pages = ?
            WHERE id = ?
            """,
            (
                finished_at,
                stats["total_locs"],
                stats["unique_blobs"],
                stats["total_pages"],
                stats["scanned_pages"],
                scan_run_id,
            ),
        )

    return get_inventory_report(case_id=case_id, db_path=db_path)


def get_inventory_report(
    case_id: str = "extincion-dominio-01",
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    with get_connection(db_path) as conn:
        case_row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        if case_row is None:
            return {
                "summary": {
                    "caseId": case_id,
                    "caseName": "Expediente Extinción de Dominio",
                    "rootPath": str(DEFAULT_SOURCE_DIR),
                    "lastScannedAt": None,
                    "totalLocations": 0,
                    "uniqueFiles": 0,
                    "duplicateLocations": 0,
                    "emptyDirs": 0,
                    "totalSizeMB": 0.0,
                    "pdfs": 0,
                    "pdfValid": 0,
                    "pdfInvalid": 0,
                    "totalPages": 0,
                    "textPages": 0,
                    "scannedPages": 0,
                    "pdfsNativeText": 0,
                    "pdfsNeedsOcr": 0,
                    "pdfsMixedOcr": 0,
                    "largePdfsOver150MB": 0,
                    "videos": 0,
                    "videosWithSrt": 0,
                    "subtitles": 0,
                    "indicesXlsm": 0,
                    "xlsmTotalEntries": 0,
                    "urlShortcuts": 0,
                },
                "folders": [],
                "duplicates": [],
                "judicialIndices": [],
                "items": [],
            }

        rows = conn.execute(
            """
            SELECT
                l.*,
                b.page_count,
                b.text_pages,
                b.scanned_pages,
                b.needs_ocr,
                b.pdf_valid,
                b.srt_segments,
                b.xlsm_entries,
                b.url_target,
                b.inspection_error
            FROM file_locations l
            LEFT JOIN file_blobs b ON b.sha256 = l.blob_sha256
            WHERE l.case_id = ? AND l.missing_on_disk = 0
            ORDER BY l.relative_path ASC
            """,
            (case_id,),
        ).fetchall()

        # Contar duplicados por sha256 dentro del expediente
        sha_paths: dict[str, list[str]] = {}
        sha_sizes: dict[str, int] = {}
        for r in rows:
            if r["blob_sha256"]:
                sha_paths.setdefault(r["blob_sha256"], []).append(r["relative_path"])
                sha_sizes[r["blob_sha256"]] = r["size_bytes"]

        duplicates = [
            {
                "sha256": sha,
                "sizeMB": round(sha_sizes[sha] / (1024 * 1024), 2),
                "count": len(paths),
                "paths": paths,
            }
            for sha, paths in sorted(sha_paths.items(), key=lambda kv: (-len(kv[1]), kv[1][0]))
            if len(paths) > 1
        ]

        # Agregación por cuaderno
        folder_agg: dict[tuple[str, str], dict[str, Any]] = {}
        items: list[dict[str, Any]] = []

        total_locations = 0
        empty_dirs = 0
        total_size_bytes = 0
        pdfs = pdf_valid = pdf_invalid = 0
        total_pages = text_pages = scanned_pages = 0
        pdfs_native = pdfs_ocr = pdfs_mixed = large_pdfs = 0
        videos = videos_with_srt = subtitles = indices_xlsm = url_shortcuts = 0

        for r in rows:
            is_empty = bool(r["is_empty_dir"])
            ext = r["extension"]
            size_bytes = r["size_bytes"]
            size_mb = round(size_bytes / (1024 * 1024), 2)
            dup_count = len(sha_paths.get(r["blob_sha256"], [])) if r["blob_sha256"] else 1

            if is_empty:
                empty_dirs += 1
            else:
                total_locations += 1
                total_size_bytes += size_bytes

                key = (r["instance_name"] or "Raíz", r["cuaderno_name"] or "Raíz")
                agg = folder_agg.setdefault(
                    key,
                    {
                        "instanceName": key[0],
                        "cuadernoName": key[1],
                        "fileCount": 0,
                        "pdfCount": 0,
                        "totalPages": 0,
                        "scannedPages": 0,
                        "sizeBytes": 0,
                    },
                )
                agg["fileCount"] += 1
                agg["sizeBytes"] += size_bytes

                if ext == ".pdf":
                    pdfs += 1
                    agg["pdfCount"] += 1
                    if r["pdf_valid"]:
                        pdf_valid += 1
                        pc = r["page_count"] or 0
                        tp = r["text_pages"] or 0
                        sp = r["scanned_pages"] or 0
                        total_pages += pc
                        text_pages += tp
                        scanned_pages += sp
                        agg["totalPages"] += pc
                        agg["scannedPages"] += sp
                        if r["status"] == "texto_nativo":
                            pdfs_native += 1
                        elif r["status"] == "pendiente_ocr":
                            pdfs_ocr += 1
                        elif r["status"] == "mixto_ocr":
                            pdfs_mixed += 1
                    else:
                        pdf_invalid += 1
                    if size_mb >= 150:
                        large_pdfs += 1
                elif ext == ".mp4":
                    videos += 1
                    if r["paired_srt_path"]:
                        videos_with_srt += 1
                elif ext == ".srt":
                    subtitles += 1
                elif ext == ".xlsm":
                    indices_xlsm += 1
                elif ext == ".url":
                    url_shortcuts += 1

            items.append(
                {
                    "id": f"loc-{r['id']}",
                    "name": r["file_name"],
                    "relativePath": r["relative_path"],
                    "folder": r["folder_path"] or "Raíz",
                    "instanceName": r["instance_name"],
                    "cuadernoName": r["cuaderno_name"],
                    "format": _format_label(ext, is_empty, r["paired_srt_path"]),
                    "extension": ext,
                    "sizeMB": size_mb,
                    "sizeBytes": size_bytes,
                    "fileMtime": r["file_mtime"],
                    "sha256": r["blob_sha256"],
                    "duplicateCount": dup_count,
                    "pages": _pages_label(ext, is_empty, r),
                    "pageCount": r["page_count"],
                    "textPages": r["text_pages"],
                    "scannedPages": r["scanned_pages"],
                    "status": _human_status(r["status"]),
                    "statusCode": r["status"],
                    "note": r["note"] or "",
                    "urlTarget": r["url_target"],
                    "pairedSrtPath": r["paired_srt_path"],
                }
            )

        xlsm_rows = conn.execute(
            """
            SELECT source_xlsm_path, COUNT(*) AS entries_count
            FROM judicial_index_entries
            WHERE case_id = ?
            GROUP BY source_xlsm_path
            ORDER BY source_xlsm_path ASC
            """,
            (case_id,),
        ).fetchall()

        judicial_indices = [
            {
                "sourceXlsmPath": xr["source_xlsm_path"],
                "cuadernoName": _extract_hierarchy(xr["source_xlsm_path"])[2],
                "entriesCount": xr["entries_count"],
            }
            for xr in xlsm_rows
        ]
        xlsm_total_entries = sum(x["entriesCount"] for x in judicial_indices)

        unique_files = len(sha_paths)
        duplicate_locations = total_locations - unique_files

        folders = [
            {
                "instanceName": v["instanceName"],
                "cuadernoName": v["cuadernoName"],
                "fileCount": v["fileCount"],
                "pdfCount": v["pdfCount"],
                "totalPages": v["totalPages"],
                "scannedPages": v["scannedPages"],
                "sizeMB": round(v["sizeBytes"] / (1024 * 1024), 2),
            }
            for _, v in sorted(folder_agg.items())
        ]

        return {
            "summary": {
                "caseId": case_row["id"],
                "caseName": case_row["name"],
                "rootPath": case_row["root_path"],
                "lastScannedAt": case_row["last_scanned_at"],
                "totalLocations": total_locations,
                "uniqueFiles": unique_files,
                "duplicateLocations": duplicate_locations,
                "emptyDirs": empty_dirs,
                "totalSizeMB": round(total_size_bytes / (1024 * 1024), 2),
                "pdfs": pdfs,
                "pdfValid": pdf_valid,
                "pdfInvalid": pdf_invalid,
                "totalPages": total_pages,
                "textPages": text_pages,
                "scannedPages": scanned_pages,
                "pdfsNativeText": pdfs_native,
                "pdfsNeedsOcr": pdfs_ocr,
                "pdfsMixedOcr": pdfs_mixed,
                "largePdfsOver150MB": large_pdfs,
                "videos": videos,
                "videosWithSrt": videos_with_srt,
                "subtitles": subtitles,
                "indicesXlsm": indices_xlsm,
                "xlsmTotalEntries": xlsm_total_entries,
                "urlShortcuts": url_shortcuts,
            },
            "folders": folders,
            "duplicates": duplicates,
            "judicialIndices": judicial_indices,
            "items": items,
        }
