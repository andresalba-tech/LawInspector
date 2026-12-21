from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import DATA_DIR, DB_PATH
from app.db.database import get_connection
from app.services.citations import resolve_citation

HISTORY_MD_PATH = DATA_DIR / "historia_del_expediente.md"


def get_history_markdown_path(
    case_id: str = "extincion-dominio-01",
    db_path: Path = DB_PATH,
) -> Path:
    """Devuelve la ruta del Markdown de historia aislada por base de datos y por expediente."""
    base_dir = DATA_DIR if Path(db_path).resolve() == Path(DB_PATH).resolve() else Path(db_path).resolve().parent
    if case_id == "extincion-dominio-01":
        return base_dir / "historia_del_expediente.md"
    safe_id = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in case_id).strip("_") or "caso"
    return base_dir / f"historia_{safe_id}.md"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def rebuild_timeline_and_markdown(
    case_id: str = "extincion-dominio-01",
    db_path: Path = DB_PATH,
    markdown_path: Path | None = None,
) -> dict[str, Any]:
    """
    Cronista determinista:
    - Consolida todas las document_extractions por event_key sin duplicar actuaciones.
    - Si una actuación apareció primero como mención (is_original_source=0) y luego llegó
      el escrito/decisión original (is_original_source=1), fusiona ambas fuentes priorizando
      el original y conservando la cita previa.
    - Si dos fuentes traen fechas distintas para el mismo hecho, marca has_discrepancy=1
      y expone ambas fechas con sus citas.
    - Regenera data/historia_del_expediente.md completamente desde SQLite.
    """
    now_iso = _utc_now()

    with get_connection(db_path) as conn:
        case_row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        case_name = case_row["name"] if case_row else "Expediente Judicial"

        rows = conn.execute(
            """
            SELECT e.*, l.relative_path, l.file_name
            FROM document_extractions e
            JOIN file_locations l ON l.id = e.location_id
            WHERE e.case_id = ?
            ORDER BY e.is_original_source DESC,
                     CASE WHEN e.extractor_mode = 'ai' THEN 0 ELSE 1 END ASC,
                     COALESCE(e.event_date, '9999-99-99') ASC,
                     e.id ASC
            """,
            (case_id,),
        ).fetchall()

        # Agrupar por event_key para consolidar fuentes múltiples sin duplicar hechos
        grouped: dict[str, list[Any]] = {}
        for r in rows:
            grouped.setdefault(r["event_key"], []).append(r)

        conn.execute("DELETE FROM timeline_event_citations WHERE event_id IN (SELECT id FROM timeline_events WHERE case_id = ?)", (case_id,))
        conn.execute("DELETE FROM timeline_events WHERE case_id = ?", (case_id,))

        consolidated_events: list[dict[str, Any]] = []

        for event_key, group in grouped.items():
            # La fila primaria prioriza: 1) fuente original, 2) extracción IA sobre determinista, 3) fecha confirmada
            primary = sorted(
                group,
                key=lambda r: (
                    0 if r["is_original_source"] else 1,
                    0 if r["extractor_mode"] == "ai" else 1,
                    0 if r["event_date"] else 1,
                    r["id"],
                ),
            )[0]

            distinct_dates = sorted({r["event_date"] for r in group if r["event_date"]})
            has_discrepancy = len(distinct_dates) > 1
            discrepancy_note = None
            if has_discrepancy:
                parts = []
                for r in group:
                    if r["event_date"]:
                        role_lbl = "original" if r["is_original_source"] else "mención"
                        parts.append(f"{r['event_date']} ({r['file_name']}, {role_lbl})")
                discrepancy_note = "Discrepancia de fechas entre fuentes: " + " vs. ".join(dict.fromkeys(parts))

            chosen_date = primary["event_date"] or (distinct_dates[0] if distinct_dates else None)
            sort_date = chosen_date or "9999-99-99"
            if has_discrepancy:
                date_label = f"{primary['date_label']} (con discrepancia: {', '.join(distinct_dates)})"
                date_certainty = "incierta"
            elif chosen_date:
                date_label = primary["date_label"]
                date_certainty = primary["date_certainty"]
            else:
                date_label = primary["date_label"]
                date_certainty = "incierta"

            has_original = any(bool(r["is_original_source"]) for r in group)
            property_refs = [r["property_ref"] for r in group if r["property_ref"]]
            property_ref = " · ".join(dict.fromkeys(property_refs)) if property_refs else None

            event_id = f"ev-{event_key}"
            conn.execute(
                """
                INSERT INTO timeline_events (
                    id, case_id, event_key, sort_date, date_label, date_certainty,
                    has_discrepancy, discrepancy_note, stage, actor, action_type,
                    title, summary, property_ref, has_original_source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    case_id,
                    event_key,
                    sort_date,
                    date_label,
                    date_certainty,
                    1 if has_discrepancy else 0,
                    discrepancy_note,
                    primary["stage"],
                    primary["actor"],
                    primary["action_type"],
                    primary["title"],
                    primary["summary"],
                    property_ref,
                    1 if has_original else 0,
                    now_iso,
                ),
            )

            seen_cits: set[str] = set()
            for r in group:
                cid = r["citation_id"]
                if cid and cid not in seen_cits:
                    seen_cits.add(cid)
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO timeline_event_citations (
                            event_id, citation_id, is_original_source, source_date_label
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (event_id, cid, r["is_original_source"], r["date_label"]),
                    )

            consolidated_events.append({"id": event_id, "sort_date": sort_date})

    # Regenerar historia_del_expediente.md a partir del estado consolidado en SQLite
    target_md_path = markdown_path or get_history_markdown_path(case_id=case_id, db_path=db_path)
    payload = get_timeline_payload(case_id=case_id, db_path=db_path)
    markdown_text = render_history_markdown(case_name=case_name, payload=payload)

    target_md_path.parent.mkdir(parents=True, exist_ok=True)
    target_md_path.write_text(markdown_text, encoding="utf-8")

    payload["markdownPath"] = str(target_md_path)
    payload["markdownPreview"] = markdown_text
    return payload


def get_timeline_payload(
    case_id: str = "extincion-dominio-01",
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    with get_connection(db_path) as conn:
        cov = conn.execute(
            """
            SELECT
                COUNT(*) AS total_files,
                SUM(CASE WHEN extension = '.pdf' THEN 1 ELSE 0 END) AS total_pdfs,
                COUNT(DISTINCT CASE WHEN extension = '.pdf' THEN blob_sha256 END) AS unique_pdfs,
                SUM(CASE WHEN status IN ('pendiente_ocr', 'mixto_ocr') THEN 1 ELSE 0 END) AS pdfs_needing_ocr
            FROM file_locations
            WHERE case_id = ? AND missing_on_disk = 0 AND is_empty_dir = 0
            """,
            (case_id,),
        ).fetchone()

        extracted_docs = conn.execute(
            """
            SELECT COUNT(DISTINCT blob_sha256) AS cnt
            FROM document_extractions
            WHERE case_id = ?
            """,
            (case_id,),
        ).fetchone()

        ai_done = conn.execute(
            """
            SELECT
                SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN status = 'in_progress' THEN 1 ELSE 0 END) AS in_progress
            FROM document_analysis_status
            WHERE case_id = ?
            """,
            (case_id,),
        ).fetchone()

        event_rows = conn.execute(
            """
            SELECT *
            FROM timeline_events
            WHERE case_id = ?
            ORDER BY sort_date ASC, has_original_source DESC, stage ASC, title ASC
            """,
            (case_id,),
        ).fetchall()

        events_out: list[dict[str, Any]] = []
        citations_map: dict[str, dict[str, Any]] = {}
        global_marker = 1
        marker_by_cit_id: dict[str, int] = {}

        for er in event_rows:
            cit_links = conn.execute(
                """
                SELECT citation_id, is_original_source, source_date_label
                FROM timeline_event_citations
                WHERE event_id = ?
                ORDER BY is_original_source DESC, citation_id ASC
                """,
                (er["id"],),
            ).fetchall()

            ev_citations = []
            for link in cit_links:
                cid = link["citation_id"]
                if cid not in citations_map:
                    try:
                        citations_map[cid] = resolve_citation(cid, db_path=db_path)
                    except KeyError:
                        continue
                if cid not in marker_by_cit_id:
                    marker_by_cit_id[cid] = global_marker
                    global_marker += 1
                ev_citations.append(
                    {
                        "citationId": cid,
                        "marker": marker_by_cit_id[cid],
                        "isOriginalSource": bool(link["is_original_source"]),
                        "sourceDateLabel": link["source_date_label"],
                    }
                )

            events_out.append(
                {
                    "id": er["id"],
                    "eventKey": er["event_key"],
                    "sortDate": er["sort_date"],
                    "dateLabel": er["date_label"],
                    "dateCertainty": er["date_certainty"],
                    "hasDiscrepancy": bool(er["has_discrepancy"]),
                    "discrepancyNote": er["discrepancy_note"],
                    "stage": er["stage"],
                    "actor": er["actor"],
                    "actionType": er["action_type"],
                    "title": er["title"],
                    "summary": er["summary"],
                    "propertyRef": er["property_ref"],
                    "hasOriginalSource": bool(er["has_original_source"]),
                    "citations": ev_citations,
                }
            )

        # Última actuación documentada por etapa/cuaderno
        last_by_stage: dict[str, dict[str, str]] = {}
        for ev in events_out:
            last_by_stage[ev["stage"]] = {
                "stage": ev["stage"],
                "dateLabel": ev["dateLabel"],
                "title": ev["title"],
            }

    return {
        "caseId": case_id,
        "coverage": {
            "totalFiles": cov["total_files"] if cov else 0,
            "totalPdfs": cov["total_pdfs"] if cov else 0,
            "uniquePdfs": cov["unique_pdfs"] if cov else 0,
            "pdfsNeedingOcr": cov["pdfs_needing_ocr"] if cov else 0,
            "documentsWithTimelineEvents": extracted_docs["cnt"] if extracted_docs else 0,
            "aiCompletedDocs": (ai_done["completed"] or 0) if ai_done else 0,
            "aiInProgressDocs": (ai_done["in_progress"] or 0) if ai_done else 0,
            "totalTimelineEvents": len(events_out),
            "discrepanciesCount": sum(1 for e in events_out if e["hasDiscrepancy"]),
        },
        "lastByStage": list(last_by_stage.values()),
        "events": events_out,
        "citations": citations_map,
    }


def render_history_markdown(case_name: str, payload: dict[str, Any]) -> str:
    cov = payload["coverage"]
    lines: list[str] = [
        f"# Historia del expediente — {case_name}",
        "",
        f"*Generado automáticamente desde SQLite el {_utc_now()[:19].replace('T', ' ')} UTC.*",
        "",
        "## Cobertura y pendientes",
        f"- **Archivos inventariados:** {cov['totalFiles']} ({cov['totalPdfs']} PDFs).",
        f"- **Documentos con actuaciones en esta cronología:** {cov['documentsWithTimelineEvents']} (análisis IA completo: {cov['aiCompletedDocs']}, en progreso: {cov['aiInProgressDocs']}).",
        f"- **Actuaciones consolidadas:** {cov['totalTimelineEvents']} (discrepancias de fecha detectadas: {cov['discrepanciesCount']}).",
        f"- **PDFs pendientes de OCR (total o mixto):** {cov['pdfsNeedingOcr']}.",
        "",
        "---",
        "",
        "## Relato cronológico con citas",
        "",
    ]

    if not payload["events"]:
        lines.append("_Aún no hay actuaciones registradas. Ejecuta el análisis piloto o el Cronista._")
    else:
        for ev in payload["events"]:
            markers = " ".join(f"[{c['marker']}]" for c in ev["citations"])
            origin_tag = "Fuente original" if ev["hasOriginalSource"] else "Solo mención en antecedentes"
            lines.append(f"### {ev['dateLabel']} — {ev['title']} {markers}".strip())
            lines.append(
                f"- **Etapa:** `{ev['stage']}` · **Actor:** {ev['actor']} · **Tipo:** {ev['actionType']} · **Certeza fecha:** {ev['dateCertainty']} · **Respaldo:** {origin_tag}"
            )
            if ev.get("propertyRef"):
                lines.append(f"- **Inmueble / referencia:** {ev['propertyRef']}")
            if ev.get("hasDiscrepancy") and ev.get("discrepancyNote"):
                lines.append(f"- **⚠ Discrepancia:** {ev['discrepancyNote']}")
            lines.append("")
            lines.append(ev["summary"])
            lines.append("")

    lines.extend(
        [
            "---",
            "",
            "## Última actuación documentada por asunto / cuaderno",
            "",
        ]
    )
    for item in payload.get("lastByStage", []):
        lines.append(f"- **{item['stage']}:** {item['dateLabel']} — {item['title']}")

    pending_items: list[str] = []
    pdfs_needing_ocr = int(cov.get("pdfsNeedingOcr") or 0)
    total_pdfs = int(cov.get("totalPdfs") or 0)
    unique_pdfs = int(cov.get("uniquePdfs") or total_pdfs)
    ai_completed = int(cov.get("aiCompletedDocs") or 0)
    remaining_ai = max(0, unique_pdfs - ai_completed)
    discrepancies = int(cov.get("discrepanciesCount") or 0)

    if pdfs_needing_ocr > 0:
        pending_items.append(
            f"- Quedan **{pdfs_needing_ocr} PDF(s)** con páginas escaneadas pendientes de OCR; ejecuta «Procesar expediente» en Documentos para incorporarlos a la búsqueda y cronología."
        )
    if remaining_ai > 0:
        pending_items.append(
            f"- Faltan **{remaining_ai} PDF(s) únicos** por revisar con el Analista IA ({ai_completed}/{unique_pdfs} completados)."
        )
    if discrepancies > 0:
        pending_items.append(
            f"- Revisar las **{discrepancies} discrepancia(s) de fecha** marcadas arriba cotejando los documentos originales citados."
        )
    if not pending_items:
        pending_items.append(
            f"- Cobertura completa sobre los **{unique_pdfs} PDF(s) únicos** inventariados (0 pendientes de OCR, {ai_completed}/{unique_pdfs} revisados por IA). Si se incorporan nuevas piezas o expedientes adicionales, ejecuta «Actualizar documentos» y «Analizar con IA»."
        )

    lines.extend(
        [
            "",
            "## Estado de pendientes y verificaciones sugeridas",
            *pending_items,
            "",
            "---",
            "",
            "## Índice de citas verificadas",
            "",
        ]
    )

    citations_map = payload.get("citations", {})
    ordered_markers: list[tuple[int, str]] = []
    seen: set[str] = set()
    for ev in payload["events"]:
        for ref in ev["citations"]:
            if ref["citationId"] not in seen:
                seen.add(ref["citationId"])
                ordered_markers.append((ref["marker"], ref["citationId"]))

    for marker, cid in sorted(ordered_markers):
        cit = citations_map.get(cid)
        if not cit:
            continue
        loc = (
            f"{cit.get('timestampStart') or 'SRT'}"
            if cit.get("fileType") == "video"
            else f"página {cit['page']} · líneas {cit['lineStart']}–{cit['lineEnd']}"
        )
        lines.append(
            f"- **[{marker}]** `{cit['relativePath']}` · {loc} · transcripción `{cit['transcriptionVersion']}`  \n"
            f"  «{cit['quote']}»"
        )

    return "\n".join(lines) + "\n"
