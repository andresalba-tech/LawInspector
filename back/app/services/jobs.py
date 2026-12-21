from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.config import DB_PATH, resolve_case_root_dir
from app.db.database import get_connection
from app.services.agents.analyst import list_phase1_key_locations, run_ai_analysis_batch
from app.services.agents.chronicler import rebuild_timeline_and_markdown
from app.services.extractor import extract_location
from app.services.inventory import scan_expediente
from app.services.ocr import is_ocr_available, run_ocr_batch, sync_all_location_ocr_statuses

_PAUSE_FLAGS: dict[str, threading.Event] = {}
_JOBS_LOCK = threading.Lock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _update_job(
    job_id: str,
    *,
    status: Optional[str] = None,
    processed_items: Optional[int] = None,
    total_items: Optional[int] = None,
    current_item: Optional[str] = None,
    summary_text: Optional[str] = None,
    error_message: Optional[str] = None,
    finished: bool = False,
    db_path: Path = DB_PATH,
) -> None:
    now_iso = _utc_now()
    fields = ["updated_at = ?"]
    values: list[Any] = [now_iso]

    if status is not None:
        fields.append("status = ?")
        values.append(status)
    if processed_items is not None:
        fields.append("processed_items = ?")
        values.append(processed_items)
    if total_items is not None:
        fields.append("total_items = ?")
        values.append(total_items)
    if current_item is not None:
        fields.append("current_item = ?")
        values.append(current_item)
    if summary_text is not None:
        fields.append("summary_text = ?")
        values.append(summary_text)
    if error_message is not None:
        fields.append("error_message = ?")
        values.append(error_message)
    if finished:
        fields.append("finished_at = ?")
        values.append(now_iso)

    values.append(job_id)
    with get_connection(db_path) as conn:
        conn.execute(f"UPDATE background_jobs SET {', '.join(fields)} WHERE id = ?", values)


def get_coverage_stats(case_id: str = "extincion-dominio-01", db_path: Path = DB_PATH) -> dict[str, Any]:
    with get_connection(db_path) as conn:
        total_pdf_pages = conn.execute(
            """
            SELECT COALESCE(SUM(page_count), 0) AS total_pages
            FROM (
                SELECT DISTINCT b.sha256, b.page_count
                FROM file_locations l
                JOIN file_blobs b ON b.sha256 = l.blob_sha256
                WHERE l.case_id = ? AND l.missing_on_disk = 0 AND l.extension = '.pdf'
            )
            """,
            (case_id,),
        ).fetchone()["total_pages"]

        page_counts = conn.execute(
            """
            SELECT p.status, COUNT(DISTINCT p.id) AS cnt
            FROM pages p
            JOIN file_locations l
              ON l.blob_sha256 = p.blob_sha256
             AND l.case_id = ?
             AND l.missing_on_disk = 0
             AND l.extension = '.pdf'
            GROUP BY p.status
            """,
            (case_id,),
        ).fetchall()
        by_status = {r["status"]: r["cnt"] for r in page_counts}

        srt_done = conn.execute(
            """
            SELECT COUNT(DISTINCT p.blob_sha256) AS cnt
            FROM pages p
            JOIN file_locations l
              ON l.blob_sha256 = p.blob_sha256
             AND l.case_id = ?
             AND l.missing_on_disk = 0
             AND l.extension = '.srt'
            """,
            (case_id,),
        ).fetchone()["cnt"]

        indexed_lines = conn.execute("SELECT COUNT(*) AS cnt FROM lines_fts").fetchone()["cnt"]

        extracted_text = by_status.get("extracted_text", 0)
        ocr_done = by_status.get("ocr_done", 0)
        pending_ocr = by_status.get("pending_ocr", 0)
        illegible = by_status.get("illegible", 0)
        processed_pdf_pages = extracted_text + ocr_done + pending_ocr + illegible
        not_extracted = max(0, total_pdf_pages - processed_pdf_pages)

        return {
            "totalPdfPages": total_pdf_pages,
            "extractedTextPages": extracted_text,
            "ocrDonePages": ocr_done,
            "pendingOcrPages": pending_ocr,
            "illegiblePages": illegible,
            "notExtractedPages": not_extracted,
            "srtExtracted": srt_done,
            "indexedLines": indexed_lines,
            "ocrEngineAvailable": is_ocr_available(),
        }


def get_jobs_payload(case_id: str = "extincion-dominio-01", db_path: Path = DB_PATH) -> dict[str, Any]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM background_jobs
            WHERE case_id = ?
            ORDER BY started_at DESC
            LIMIT 10
            """,
            (case_id,),
        ).fetchall()

    jobs = [
        {
            "id": r["id"],
            "jobType": r["job_type"],
            "status": r["status"],
            "processedItems": r["processed_items"],
            "totalItems": r["total_items"],
            "currentItem": r["current_item"],
            "summaryText": r["summary_text"],
            "errorMessage": r["error_message"],
            "startedAt": r["started_at"],
            "updatedAt": r["updated_at"],
            "finishedAt": r["finished_at"],
        }
        for r in rows
    ]

    return {
        "caseId": case_id,
        "coverage": get_coverage_stats(case_id=case_id, db_path=db_path),
        "jobs": jobs,
    }


def request_pause_job(job_id: str) -> bool:
    with _JOBS_LOCK:
        ev = _PAUSE_FLAGS.get(job_id)
        if ev is not None:
            ev.set()
            return True
    return False


def start_extract_all_job(
    case_id: str = "extincion-dominio-01",
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Lanza un trabajo en segundo plano que extrae todas las páginas nativas de todos los PDFs y .srt."""
    job_id = f"job-{uuid.uuid4().hex[:10]}"
    now_iso = _utc_now()
    pause_ev = threading.Event()

    with get_connection(db_path) as conn:
        # Un location representativo por cada blob único (.pdf y .srt)
        targets = conn.execute(
            """
            SELECT MIN(id) AS id, MIN(relative_path) AS relative_path, extension
            FROM file_locations
            WHERE case_id = ? AND missing_on_disk = 0 AND is_empty_dir = 0
              AND extension IN ('.pdf', '.srt')
            GROUP BY blob_sha256
            ORDER BY relative_path ASC
            """,
            (case_id,),
        ).fetchall()

        conn.execute(
            """
            INSERT INTO background_jobs (
                id, case_id, job_type, status, processed_items, total_items,
                current_item, summary_text, started_at, updated_at
            ) VALUES (?, ?, 'extract_all', 'running', 0, ?, 'Iniciando extracción masiva...', '', ?, ?)
            """,
            (job_id, case_id, len(targets), now_iso, now_iso),
        )

    with _JOBS_LOCK:
        _PAUSE_FLAGS[job_id] = pause_ev

    def _worker() -> None:
        extracted_pages_total = 0
        pending_ocr_total = 0
        lines_total = 0
        processed_docs = 0
        try:
            for t in targets:
                if pause_ev.is_set():
                    _update_job(
                        job_id,
                        status="paused",
                        processed_items=processed_docs,
                        summary_text=(
                            f"Pausado tras {processed_docs}/{len(targets)} documentos "
                            f"({extracted_pages_total} págs texto, {pending_ocr_total} pendientes OCR)."
                        ),
                        finished=True,
                        db_path=db_path,
                    )
                    return

                _update_job(
                    job_id,
                    processed_items=processed_docs,
                    current_item=t["relative_path"],
                    db_path=db_path,
                )
                res = extract_location(t["id"], force=False, db_path=db_path)
                extracted_pages_total += res["extractedPages"]
                pending_ocr_total += res["pendingOcrPages"]
                lines_total += res["totalLines"]
                processed_docs += 1

            _update_job(
                job_id,
                status="completed",
                processed_items=processed_docs,
                current_item="Completado",
                summary_text=(
                    f"{processed_docs} documentos únicos procesados · "
                    f"+{extracted_pages_total} págs texto extraídas · "
                    f"+{pending_ocr_total} págs marcadas para OCR · +{lines_total} líneas FTS5."
                ),
                finished=True,
                db_path=db_path,
            )
        except Exception as exc:
            _update_job(
                job_id,
                status="failed",
                processed_items=processed_docs,
                error_message=str(exc),
                finished=True,
                db_path=db_path,
            )
        finally:
            with _JOBS_LOCK:
                _PAUSE_FLAGS.pop(job_id, None)

    threading.Thread(target=_worker, daemon=True, name=f"worker-{job_id}").start()
    return {"jobId": job_id, "status": "running", "totalItems": len(targets)}


def start_ocr_job(
    case_id: str = "extincion-dominio-01",
    cuaderno: Optional[str] = None,
    max_pages: int = 25,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Lanza un lote de OCR local (RapidOCR) en segundo plano con pausa y checkpoints por página."""
    if not is_ocr_available():
        raise RuntimeError("rapidocr-onnxruntime no está instalado en back/.venv.")

    job_id = f"job-{uuid.uuid4().hex[:10]}"
    now_iso = _utc_now()
    pause_ev = threading.Event()

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO background_jobs (
                id, case_id, job_type, status, processed_items, total_items,
                current_item, summary_text, started_at, updated_at
            ) VALUES (?, ?, 'ocr_batch', 'running', 0, ?, 'Preparando lote OCR local...', '', ?, ?)
            """,
            (job_id, case_id, max_pages, now_iso, now_iso),
        )

    with _JOBS_LOCK:
        _PAUSE_FLAGS[job_id] = pause_ev

    def _on_progress(done: int, total: int, label: str) -> None:
        _update_job(
            job_id,
            processed_items=done,
            total_items=total,
            current_item=label,
            db_path=db_path,
        )

    def _worker() -> None:
        try:
            res = run_ocr_batch(
                case_id=case_id,
                cuaderno=cuaderno,
                max_pages=max_pages,
                stop_check=pause_ev.is_set,
                on_progress=_on_progress,
                db_path=db_path,
            )
            final_status = "paused" if res["paused"] else "completed"
            _update_job(
                job_id,
                status=final_status,
                processed_items=res["processed"],
                total_items=res["totalQueued"],
                current_item="Pausado" if res["paused"] else "Completado",
                summary_text=(
                    f"OCR procesó {res['processed']}/{res['totalQueued']} págs "
                    f"(legibles: {res['ocrDone']}, ilegibles: {res['illegible']}, errores: {res['errors']})."
                ),
                finished=True,
                db_path=db_path,
            )
        except Exception as exc:
            _update_job(
                job_id,
                status="failed",
                error_message=str(exc),
                finished=True,
                db_path=db_path,
            )
        finally:
            with _JOBS_LOCK:
                _PAUSE_FLAGS.pop(job_id, None)

    threading.Thread(target=_worker, daemon=True, name=f"worker-{job_id}").start()
    return {"jobId": job_id, "status": "running", "maxPages": max_pages}


def start_full_pipeline_job(
    case_id: str = "extincion-dominio-01",
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """
    Flujo unificado para abogados (un solo botón):
    1) Escanea la carpeta del expediente, 2) extrae texto nativo de archivos nuevos,
    3) aplica OCR local a páginas escaneadas pendientes (pausable) y 4) actualiza estados y cronología.
    """
    job_id = f"job-{uuid.uuid4().hex[:10]}"
    now_iso = _utc_now()
    pause_ev = threading.Event()

    with get_connection(db_path) as conn:
        case_row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        case_name = case_row["name"] if case_row else "Expediente"
        root_path = resolve_case_root_dir(case_row["root_path"], case_name) if case_row else None

        conn.execute(
            """
            INSERT INTO background_jobs (
                id, case_id, job_type, status, processed_items, total_items,
                current_item, summary_text, started_at, updated_at
            ) VALUES (?, ?, 'full_pipeline', 'running', 0, 100, 'Verificando archivos de la carpeta...', '', ?, ?)
            """,
            (job_id, case_id, now_iso, now_iso),
        )

    with _JOBS_LOCK:
        _PAUSE_FLAGS[job_id] = pause_ev

    def _worker() -> None:
        try:
            # 1. Inventario
            scan_expediente(case_id=case_id, case_name=case_name, source_dir=root_path, db_path=db_path)
            if pause_ev.is_set():
                _update_job(job_id, status="paused", summary_text="Pausado tras actualizar inventario.", finished=True, db_path=db_path)
                return

            # 2. Extracción nativa de archivos aún sin extraer
            with get_connection(db_path) as conn:
                targets = conn.execute(
                    """
                    SELECT MIN(id) AS id, MIN(relative_path) AS relative_path
                    FROM file_locations
                    WHERE case_id = ? AND missing_on_disk = 0 AND is_empty_dir = 0
                      AND extension IN ('.pdf', '.srt')
                    GROUP BY blob_sha256
                    ORDER BY relative_path ASC
                    """,
                    (case_id,),
                ).fetchall()

            extracted_new = 0
            for idx, t in enumerate(targets, start=1):
                if pause_ev.is_set():
                    _update_job(
                        job_id,
                        status="paused",
                        processed_items=idx - 1,
                        total_items=len(targets),
                        summary_text=f"Pausado durante la lectura de documentos ({idx - 1}/{len(targets)}).",
                        finished=True,
                        db_path=db_path,
                    )
                    return
                _update_job(
                    job_id,
                    processed_items=idx,
                    total_items=len(targets),
                    current_item=f"Leyendo: {t['relative_path']}",
                    db_path=db_path,
                )
                res = extract_location(t["id"], force=False, db_path=db_path)
                extracted_new += res["extractedPages"]

            # 3. OCR sobre páginas escaneadas pendientes (si las hay)
            ocr_done = 0
            if is_ocr_available():
                def _on_ocr(done: int, total: int, label: str) -> None:
                    _update_job(
                        job_id,
                        processed_items=done,
                        total_items=max(total, 1),
                        current_item=f"Leyendo escaneo: {label}",
                        db_path=db_path,
                    )

                ocr_res = run_ocr_batch(
                    case_id=case_id,
                    max_pages=5000,
                    stop_check=pause_ev.is_set,
                    on_progress=_on_ocr,
                    db_path=db_path,
                )
                ocr_done = ocr_res["ocrDone"]
                sync_all_location_ocr_statuses(db_path=db_path)
                if ocr_res["paused"]:
                    _update_job(
                        job_id,
                        status="paused",
                        processed_items=ocr_res["processed"],
                        total_items=ocr_res["totalQueued"],
                        summary_text=f"Pausado tras leer {ocr_res['processed']} páginas escaneadas (avance guardado).",
                        finished=True,
                        db_path=db_path,
                    )
                    return

            # 4. Actualizar resumen cronológico
            rebuild_timeline_and_markdown(case_id=case_id, db_path=db_path)
            cov = get_coverage_stats(case_id=case_id, db_path=db_path)
            readable = cov["extractedTextPages"] + cov["ocrDonePages"]
            _update_job(
                job_id,
                status="completed",
                processed_items=readable,
                total_items=max(cov["totalPdfPages"], 1),
                current_item="Expediente al día",
                summary_text=(
                    f"Expediente listo: {readable}/{cov['totalPdfPages']} páginas legibles "
                    f"(+{extracted_new} texto nuevo, +{ocr_done} escaneadas leídas)."
                ),
                finished=True,
                db_path=db_path,
            )
        except Exception as exc:
            _update_job(
                job_id,
                status="failed",
                error_message=str(exc),
                finished=True,
                db_path=db_path,
            )
        finally:
            with _JOBS_LOCK:
                _PAUSE_FLAGS.pop(job_id, None)

    threading.Thread(target=_worker, daemon=True, name=f"worker-{job_id}").start()
    return {"jobId": job_id, "status": "running"}


def start_ai_analysis_job(
    case_id: str = "extincion-dominio-01",
    preset: str = "phase1",
    cuaderno: Optional[str] = None,
    section_size: int = 8,
    page_strategy: str = "smart",
    preferred_provider: str = "auto",
    pace_seconds: float = 2.5,
    force: bool = False,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Inicia un job reanudable en segundo plano para analizar piezas clave (Fase 1), todo el expediente (Fase 2) o un cuaderno."""
    norm_preset = "all" if preset == "all" else "phase1"
    targets = list_phase1_key_locations(case_id=case_id, cuaderno=cuaderno, preset=norm_preset, db_path=db_path)
    pending = targets if force else [t for t in targets if not t["alreadyCompleted"]]

    job_id = f"job-{uuid.uuid4().hex[:10]}"
    now_iso = _utc_now()
    pause_ev = threading.Event()
    label_scope = cuaderno or ("Fase 2 (todo el expediente)" if norm_preset == "all" else "Fase 1 (piezas clave)")

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO background_jobs (
                id, case_id, job_type, status, processed_items, total_items,
                current_item, summary_text, started_at, updated_at
            ) VALUES (?, ?, 'ai_analysis', 'running', 0, ?, ?, '', ?, ?)
            """,
            (
                job_id,
                case_id,
                max(len(pending), 1),
                f"Iniciando análisis IA: {label_scope} ({len(pending)} pendientes)...",
                now_iso,
                now_iso,
            ),
        )

    with _JOBS_LOCK:
        _PAUSE_FLAGS[job_id] = pause_ev

    def _on_progress(done: int, total: int, label: str) -> None:
        _update_job(
            job_id,
            processed_items=done,
            total_items=max(total, 1),
            current_item=label,
            db_path=db_path,
        )

    def _worker() -> None:
        try:
            res = run_ai_analysis_batch(
                case_id=case_id,
                preset=norm_preset,
                cuaderno=cuaderno,
                section_size=section_size,
                page_strategy="full" if page_strategy == "full" else "smart",
                preferred_provider=preferred_provider,
                pace_seconds=pace_seconds,
                force=force,
                stop_check=pause_ev.is_set,
                on_progress=_on_progress,
                db_path=db_path,
            )
            final_status = "paused" if res["paused"] else "completed"
            err_suffix = f", errores: {len(res['errors'])}" if res["errors"] else ""
            summary = (
                f"Análisis IA ({label_scope}): {res['completedNow']}/{res['queuedNow']} documentos analizados "
                f"(+{res['extractionsSavedNow']} actuaciones verificadas{err_suffix})."
            )
            _update_job(
                job_id,
                status=final_status,
                processed_items=res["completedNow"],
                total_items=max(res["queuedNow"], 1),
                current_item="Pausado por el usuario" if res["paused"] else "Cronología IA actualizada",
                summary_text=summary,
                finished=True,
                db_path=db_path,
            )
        except Exception as exc:
            _update_job(
                job_id,
                status="failed",
                error_message=str(exc),
                finished=True,
                db_path=db_path,
            )
        finally:
            with _JOBS_LOCK:
                _PAUSE_FLAGS.pop(job_id, None)

    threading.Thread(target=_worker, daemon=True, name=f"worker-{job_id}").start()
    return {
        "jobId": job_id,
        "status": "running",
        "totalTargets": len(targets),
        "pendingNow": len(pending),
    }
