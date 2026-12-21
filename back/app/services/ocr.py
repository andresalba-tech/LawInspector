from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Callable, Optional

import pymupdf

from app.config import DB_PATH, resolve_case_file_path
from app.db.database import get_connection
from app.services.extractor import _detect_folio, _save_page_version

_OCR_LOCK = threading.Lock()
_OCR_ENGINE: Any = None


def is_ocr_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def _get_ocr_engine() -> Any:
    global _OCR_ENGINE
    with _OCR_LOCK:
        if _OCR_ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR

            _OCR_ENGINE = RapidOCR()
        return _OCR_ENGINE


def _run_rapidocr_on_png(png_bytes: bytes) -> list[dict[str, Any]]:
    engine = _get_ocr_engine()
    result, _ = engine(png_bytes)
    if not result:
        return []

    raw_items: list[tuple[float, float, str, list[float]]] = []
    for box, text, _score in result:
        cleaned = " ".join(str(text).split()).strip()
        if not cleaned:
            continue
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        bbox = [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)]
        raw_items.append((bbox[1], bbox[0], cleaned, bbox))

    # Orden visual top-to-bottom con tolerancia vertical de ~10px en 180 DPI
    raw_items.sort(key=lambda it: (round(it[0] / 10.0), it[1]))

    lines: list[dict[str, Any]] = []
    for idx, (_, _, text, bbox) in enumerate(raw_items, start=1):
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


def ocr_single_page(
    location_id: int,
    page_number: int,
    dpi: int = 180,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """
    Aplica OCR local (RapidOCR) a una sola página escaneada y guarda una nueva versión
    (v2 si ya existía v1) preservando intactas todas las versiones y citas anteriores.
    """
    if not is_ocr_available():
        raise RuntimeError("rapidocr-onnxruntime no está instalado en back/.venv.")

    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT l.id, l.relative_path, l.extension, l.blob_sha256, c.root_path
            FROM file_locations l
            JOIN cases c ON c.id = l.case_id
            WHERE l.id = ?
            """,
            (location_id,),
        ).fetchone()
        if row is None or not row["blob_sha256"]:
            raise ValueError(f"Documento no encontrado: {location_id}")
        if row["extension"].lower() != ".pdf":
            raise ValueError("El OCR solo aplica a archivos PDF.")

        pdf_path = resolve_case_file_path(row["root_path"], row["relative_path"])
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF no encontrado en disco: {pdf_path}")
        blob_sha = row["blob_sha256"]

    with pymupdf.open(pdf_path) as doc:
        if page_number < 1 or page_number > len(doc):
            raise IndexError(f"Página {page_number} fuera de rango (1..{len(doc)}).")
        page = doc[page_number - 1]
        # Evitar explosión de RAM/tiempo en planos arquitectónicos gigantes limitando el lado mayor a 2400 px
        rect = page.rect
        max_dim_pts = max(rect.width, rect.height, 1.0)
        scale = min(dpi / 72.0, 2400.0 / max_dim_pts)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
        png_bytes = pix.tobytes("png")

    lines = _run_rapidocr_on_png(png_bytes)
    char_count = sum(len("".join(item["text"].split())) for item in lines)
    folio = _detect_folio(lines)
    status = "ocr_done" if char_count >= 12 else "illegible"

    with get_connection(db_path) as conn:
        saved = _save_page_version(
            conn=conn,
            blob_sha256=blob_sha,
            page_number=page_number,
            status=status,
            lines=lines,
            engine="rapidocr",
            version_prefix="v",
            folio_label=folio,
            note=f"OCR local RapidOCR a {dpi} DPI ({len(lines)} líneas, {char_count} caracteres).",
        )
        _sync_blob_location_status(conn, blob_sha)

    return {
        "locationId": location_id,
        "relativePath": row["relative_path"],
        "page": page_number,
        "status": status,
        "versionLabel": saved["versionLabel"],
        "lineCount": saved["lineCount"],
        "charCount": char_count,
    }


def _sync_blob_location_status(conn, blob_sha: str) -> None:
    """Actualiza file_locations.status y note cuando terminan páginas de OCR de un PDF."""
    counts = conn.execute(
        """
        SELECT status, COUNT(*) AS cnt
        FROM pages
        WHERE blob_sha256 = ?
        GROUP BY status
        """,
        (blob_sha,),
    ).fetchall()
    if not counts:
        return
    by_st = {r["status"]: r["cnt"] for r in counts}
    pending = by_st.get("pending_ocr", 0)
    ocr_done = by_st.get("ocr_done", 0)
    text_done = by_st.get("extracted_text", 0)
    illegible = by_st.get("illegible", 0)
    total = sum(by_st.values())

    if pending == 0 and (ocr_done > 0 or illegible > 0):
        new_status = "ocr_completado" if illegible == 0 else "ocr_parcial_ilegible"
        note = (
            f"PDF procesado al 100% ({text_done} págs texto nativo, {ocr_done} págs OCR"
            + (f", {illegible} págs en blanco/ilegibles" if illegible else "")
            + f" de {total} págs)."
        )
        conn.execute(
            "UPDATE file_locations SET status = ?, note = ? WHERE blob_sha256 = ? AND extension = '.pdf'",
            (new_status, note, blob_sha),
        )


def sync_all_location_ocr_statuses(db_path: Path = DB_PATH) -> int:
    """Sincroniza el estado de todos los PDFs en file_locations con los resultados de OCR en pages."""
    with get_connection(db_path) as conn:
        blobs = [
            r["blob_sha256"]
            for r in conn.execute(
                "SELECT DISTINCT blob_sha256 FROM pages WHERE status IN ('ocr_done', 'illegible')"
            ).fetchall()
        ]
        for b in blobs:
            _sync_blob_location_status(conn, b)
        return len(blobs)


def list_pending_ocr_pages(
    case_id: str = "extincion-dominio-01",
    cuaderno: Optional[str] = None,
    limit: int = 100,
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        sql = """
            SELECT
                MIN(l.id) AS location_id,
                MIN(l.relative_path) AS relative_path,
                MIN(l.cuaderno_name) AS cuaderno_name,
                p.blob_sha256,
                p.page_number
            FROM pages p
            JOIN file_locations l
              ON l.blob_sha256 = p.blob_sha256
             AND l.case_id = ?
             AND l.missing_on_disk = 0
             AND l.extension = '.pdf'
            WHERE p.status = 'pending_ocr'
        """
        params: list[Any] = [case_id]
        if cuaderno and cuaderno != "ALL":
            sql += " AND (l.cuaderno_name = ? OR l.instance_name = ?)"
            params.extend([cuaderno, cuaderno])

        sql += " GROUP BY p.blob_sha256, p.page_number ORDER BY relative_path ASC, p.page_number ASC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        return [
            {
                "locationId": r["location_id"],
                "relativePath": r["relative_path"],
                "cuadernoName": r["cuaderno_name"],
                "pageNumber": r["page_number"],
            }
            for r in rows
        ]


def run_ocr_batch(
    case_id: str = "extincion-dominio-01",
    cuaderno: Optional[str] = None,
    max_pages: int = 25,
    dpi: int = 180,
    stop_check: Optional[Callable[[], bool]] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Ejecuta OCR por lote sobre páginas pending_ocr con checkpoint por página y pausa cooperativa."""
    pending = list_pending_ocr_pages(
        case_id=case_id, cuaderno=cuaderno, limit=max_pages, db_path=db_path
    )
    total = len(pending)
    processed = 0
    ocr_ok = 0
    illegible = 0
    errors = 0
    paused = False

    for item in pending:
        if stop_check and stop_check():
            paused = True
            break
        label = f"{item['relativePath']} · p.{item['pageNumber']}"
        try:
            res = ocr_single_page(
                location_id=item["locationId"],
                page_number=item["pageNumber"],
                dpi=dpi,
                db_path=db_path,
            )
            if res["status"] == "ocr_done":
                ocr_ok += 1
            else:
                illegible += 1
        except Exception as exc:
            errors += 1
            print(f"[OCR ERROR] {label}: {type(exc).__name__}: {exc}", flush=True)
        processed += 1
        if on_progress:
            on_progress(processed, total, label)

    return {
        "totalQueued": total,
        "processed": processed,
        "ocrDone": ocr_ok,
        "illegible": illegible,
        "errors": errors,
        "paused": paused,
    }
