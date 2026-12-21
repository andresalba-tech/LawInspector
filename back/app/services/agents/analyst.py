from __future__ import annotations

import math
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from pydantic import BaseModel, Field

from app.config import DB_PATH
from app.db.database import get_connection
from app.services.agents.query_agent import _snap_citation_span_deterministically
from app.services.citations import create_citation
from app.services.llm import MultiProviderLLMClient


class ExtractedActuacion(BaseModel):
    event_key: str = Field(
        ...,
        description="Clave corta en snake_case que identifica el hecho procesal para fusionar duplicados (ej. sentencia_primera_instancia, auto_avoca_conocimiento_apelacion, peticion_fiscalia_extincion).",
    )
    event_date: Optional[str] = Field(
        default=None,
        description="Fecha ISO YYYY-MM-DD del hecho procesal si consta claramente; si no consta, null.",
    )
    date_label: str = Field(
        ...,
        description="Etiqueta legible de la fecha (ej. '12 de marzo de 2024' o 'Fecha incierta (mencionada en sentencia)').",
    )
    date_certainty: Literal["confirmada", "incierta", "pendiente"]
    document_date: Optional[str] = Field(
        default=None,
        description="Fecha ISO YYYY-MM-DD del documento si difiere de la fecha del hecho mencionado.",
    )
    actor: str = Field(
        ...,
        description="Quién realiza la actuación (Fiscalía, Defensa, Juzgado, Tribunal, Secretaría, Afectado, Declarante).",
    )
    action_type: Literal["peticion", "decision", "recurso", "tramite", "declaracion", "otro"]
    title: str = Field(..., description="Título breve y claro de la actuación procesal.")
    summary: str = Field(
        ...,
        description="Resumen claro en español sencillo de qué pidió, alegó o resolvió, sin inventar hechos.",
    )
    property_ref: Optional[str] = Field(
        default=None,
        description="Matrícula, predio o porción del inmueble mencionada en este pasaje, o null.",
    )
    is_original_source: bool = Field(
        ...,
        description="true si este documento ES la providencia/escrito original de la actuación; false si solo la menciona al relatar antecedentes.",
    )
    page: int = Field(..., ge=1, description="Número de página exacta donde consta el pasaje.")
    line_start: int = Field(..., ge=1, description="Número de línea inicial [L#].")
    line_end: int = Field(..., ge=1, description="Número de línea final [L#].")
    quoted_text: str = Field(
        ...,
        description="Cita literal breve copiada exactamente de las líneas line_start..line_end.",
    )


class SectionAnalysisOutput(BaseModel):
    actuaciones: list[ExtractedActuacion] = Field(default_factory=list)


ANALYST_SYSTEM_PROMPT = """Eres el Analista Documental de LawInspector. Extraes actuaciones procesales estructuradas a partir de páginas reales de un expediente judicial colombiano.

REGLAS ESTRICTAS:
1. Extrae SOLO actuaciones relevantes que consten explícitamente en las líneas entregadas (peticiones, decisiones judiciales, recursos, autos de trámite, constancias relevantes). Si una sección es solo lista de direcciones o texto repetitivo sin actuación nueva, devuelve actuaciones=[].
2. Distingue con rigor:
   - is_original_source = true: cuando el documento que estás leyendo ES la decisión, auto, constancia o memorial original.
   - is_original_source = false: cuando el documento (por ejemplo una sentencia) solo MENCIONA una petición o auto anterior en sus antecedentes.
3. Separa la fecha del hecho (event_date) de la fecha del documento (document_date). Si la fecha del hecho no consta con certeza, deja event_date=null y date_certainty="incierta".
4. Usa claves event_key consistentes en snake_case sin tildes (ej. "auto_avoca_conocimiento_tribunal", "sentencia_primera_instancia", "peticion_levantamiento_medidas_defensa") para que el Cronista pueda fusionar menciones posteriores con el documento original.
5. Copia quoted_text literalmente de las líneas exactas [L#] de la página indicada."""

SPANISH_MONTHS = {
    "enero": "01",
    "febrero": "02",
    "marzo": "03",
    "abril": "04",
    "mayo": "05",
    "junio": "06",
    "julio": "07",
    "agosto": "08",
    "septiembre": "09",
    "setiembre": "09",
    "octubre": "10",
    "noviembre": "11",
    "diciembre": "12",
}

DATE_LONG_RE = re.compile(
    r"\b(\d{1,2})\s+de\s+(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)\s+(?:de|del)\s+(20\d{2}|19\d{2})\b",
    re.IGNORECASE,
)
DATE_ISO_RE = re.compile(r"\b(20\d{2}|19\d{2})[-/](\d{2})[-/](\d{2})\b")
DATE_DMY_RE = re.compile(r"\b(\d{2})[-/](\d{2})[-/](20\d{2}|19\d{2})\b")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_event_key(raw_key: str) -> str:
    decomposed = unicodedata.normalize("NFKD", raw_key)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_only).strip("_")
    return slug[:80] or "actuacion_procesal"


def _detect_date_in_text(text: str) -> tuple[Optional[str], Optional[str]]:
    m = DATE_LONG_RE.search(text)
    if m:
        day = int(m.group(1))
        month_name = m.group(2).lower()
        month = SPANISH_MONTHS[month_name]
        year = m.group(3)
        return f"{year}-{month}-{day:02d}", f"{day} de {month_name} de {year}"
    m2 = DATE_ISO_RE.search(text)
    if m2:
        return f"{m2.group(1)}-{m2.group(2)}-{m2.group(3)}", f"{m2.group(1)}-{m2.group(2)}-{m2.group(3)}"
    m3 = DATE_DMY_RE.search(text)
    if m3:
        d, mo, y = int(m3.group(1)), int(m3.group(2)), m3.group(3)
        if 1 <= d <= 31 and 1 <= mo <= 12:
            return f"{y}-{mo:02d}-{d:02d}", f"{d:02d}/{mo:02d}/{y}"
    return None, None


def list_phase1_key_locations(
    case_id: str = "extincion-dominio-01",
    cuaderno: Optional[str] = None,
    preset: Literal["phase1", "all"] = "phase1",
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    """
    Selecciona de forma determinista los documentos objetivo para el Analista IA:
    - `cuaderno != None`: todos los PDFs legibles de ese cuaderno o instancia.
    - `preset == 'phase1'`: las piezas procesales clave (demanda, sentencia, apelaciones, Tribunal, contestaciones y controles).
    - `preset == 'all'` (Fase 2): todos los PDFs legibles del expediente, priorizando cuadernos estructurales antes del volumen de trámites de C02.
    Deduplica por `blob_sha256`.
    """
    with get_connection(db_path) as conn:
        if cuaderno:
            rows = conn.execute(
                """
                SELECT MIN(l.id) AS location_id, l.blob_sha256,
                       MIN(l.relative_path) AS relative_path,
                       MIN(l.instance_name) AS instance_name,
                       MIN(l.cuaderno_name) AS cuaderno_name,
                       MIN(l.file_name) AS file_name,
                       COALESCE(b.page_count, 1) AS page_count
                FROM file_locations l
                JOIN file_blobs b ON b.sha256 = l.blob_sha256
                JOIN pages p ON p.blob_sha256 = l.blob_sha256 AND p.status IN ('extracted_text', 'ocr_done') AND p.active_version_id IS NOT NULL
                WHERE l.case_id = ? AND l.missing_on_disk = 0 AND l.is_empty_dir = 0
                  AND lower(l.extension) = '.pdf'
                  AND (l.cuaderno_name = ? OR l.instance_name = ?)
                GROUP BY l.blob_sha256
                ORDER BY relative_path ASC
                """,
                (case_id, cuaderno, cuaderno),
            ).fetchall()
        elif preset == "all":
            rows = conn.execute(
                """
                SELECT MIN(l.id) AS location_id, l.blob_sha256,
                       MIN(l.relative_path) AS relative_path,
                       MIN(l.instance_name) AS instance_name,
                       MIN(l.cuaderno_name) AS cuaderno_name,
                       MIN(l.file_name) AS file_name,
                       COALESCE(b.page_count, 1) AS page_count
                FROM file_locations l
                JOIN file_blobs b ON b.sha256 = l.blob_sha256
                JOIN pages p ON p.blob_sha256 = l.blob_sha256 AND p.status IN ('extracted_text', 'ocr_done') AND p.active_version_id IS NOT NULL
                WHERE l.case_id = ? AND l.missing_on_disk = 0 AND l.is_empty_dir = 0
                  AND lower(l.extension) = '.pdf'
                GROUP BY l.blob_sha256
                ORDER BY
                  CASE
                    WHEN lower(cuaderno_name) LIKE '%c02juzgado%' THEN 2
                    ELSE 1
                  END ASC,
                  instance_name ASC,
                  cuaderno_name ASC,
                  file_name ASC
                """,
                (case_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT MIN(l.id) AS location_id, l.blob_sha256,
                       MIN(l.relative_path) AS relative_path,
                       MIN(l.instance_name) AS instance_name,
                       MIN(l.cuaderno_name) AS cuaderno_name,
                       MIN(l.file_name) AS file_name,
                       COALESCE(b.page_count, 1) AS page_count
                FROM file_locations l
                JOIN file_blobs b ON b.sha256 = l.blob_sha256
                JOIN pages p ON p.blob_sha256 = l.blob_sha256 AND p.status IN ('extracted_text', 'ocr_done') AND p.active_version_id IS NOT NULL
                WHERE l.case_id = ? AND l.missing_on_disk = 0 AND l.is_empty_dir = 0
                  AND lower(l.extension) = '.pdf'
                  AND (
                    lower(l.cuaderno_name) LIKE '%tribunalapelacionsentencia%'
                    OR (lower(l.file_name) LIKE '%demanda%' AND lower(l.file_name) NOT LIKE '%anexo%')
                    OR (
                        lower(l.file_name) LIKE '%sentencia%'
                        AND lower(l.file_name) NOT LIKE '%notifica%'
                        AND lower(l.file_name) NOT LIKE '%oficio%'
                    )
                    OR lower(l.file_name) LIKE '%recursoapelacion%'
                    OR lower(l.file_name) LIKE '%concedeapelacion%'
                    OR lower(l.file_name) LIKE '%remiteentregaapelacion%'
                    OR lower(l.file_name) LIKE '%avoca%'
                    OR lower(l.file_name) LIKE '%contesta%demanda%'
                    OR (lower(l.instance_name) LIKE '%control%' AND COALESCE(b.page_count, 1) <= 20)
                  )
                GROUP BY l.blob_sha256
                ORDER BY instance_name ASC, cuaderno_name ASC, file_name ASC
                """,
                (case_id,),
            ).fetchall()

            # Fallback para expedientes pequeños o con nombres distintos a los estándar
            if not rows:
                rows = conn.execute(
                    """
                    SELECT MIN(l.id) AS location_id, l.blob_sha256,
                           MIN(l.relative_path) AS relative_path,
                           MIN(l.instance_name) AS instance_name,
                           MIN(l.cuaderno_name) AS cuaderno_name,
                           MIN(l.file_name) AS file_name,
                           COALESCE(b.page_count, 1) AS page_count
                    FROM file_locations l
                    JOIN file_blobs b ON b.sha256 = l.blob_sha256
                    JOIN pages p ON p.blob_sha256 = l.blob_sha256 AND p.status IN ('extracted_text', 'ocr_done') AND p.active_version_id IS NOT NULL
                    WHERE l.case_id = ? AND l.missing_on_disk = 0 AND l.is_empty_dir = 0
                      AND lower(l.extension) = '.pdf'
                    GROUP BY l.blob_sha256
                    ORDER BY page_count DESC, relative_path ASC
                    LIMIT 25
                    """,
                    (case_id,),
                ).fetchall()

        done_shas = {
            r["blob_sha256"]
            for r in conn.execute(
                "SELECT blob_sha256 FROM document_analysis_status WHERE case_id = ? AND status = 'completed'",
                (case_id,),
            ).fetchall()
        }

    return [
        {
            "locationId": int(r["location_id"]),
            "blobSha256": r["blob_sha256"],
            "relativePath": r["relative_path"],
            "instanceName": r["instance_name"],
            "cuadernoName": r["cuaderno_name"],
            "fileName": r["file_name"],
            "pageCount": int(r["page_count"] or 1),
            "alreadyCompleted": r["blob_sha256"] in done_shas,
        }
        for r in rows
    ]


def analyze_document_with_ai(
    location_id: int,
    *,
    section_size: int = 6,
    max_sections: Optional[int] = None,
    page_strategy: Literal["full", "smart"] = "full",
    preferred_provider: str = "auto",
    force: bool = False,
    stop_check: Optional[Callable[[], bool]] = None,
    on_section_done: Optional[Callable[[int, int, str], None]] = None,
    llm_client: Optional[MultiProviderLLMClient] = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """
    Ejecuta el Analista documental por secciones con checkpoint atómico por sección.
    Si el documento (o un duplicado con el mismo sha256) ya fue completado y force=False, reutiliza el resultado.
    Si una corrida anterior se interrumpió, reanuda desde last_section_done + 1 sin duplicar hechos.
    En `page_strategy='smart'`, documentos de más de 24 páginas analizan las primeras 12 y las últimas 12
    páginas legibles (portada, hechos, pretensiones, consideraciones finales y parte resolutiva).
    """
    client = llm_client or MultiProviderLLMClient()

    with get_connection(db_path) as conn:
        loc = conn.execute("SELECT * FROM file_locations WHERE id = ?", (location_id,)).fetchone()
        if loc is None or not loc["blob_sha256"]:
            raise ValueError(f"Ubicación sin archivo válido: {location_id}")

        case_id = loc["case_id"]
        blob_sha = loc["blob_sha256"]
        stage = f"{loc['instance_name'] or 'Expediente'} · {loc['cuaderno_name'] or ''}".strip(" ·")

        status_row = conn.execute(
            "SELECT * FROM document_analysis_status WHERE case_id = ? AND blob_sha256 = ?",
            (case_id, blob_sha),
        ).fetchone()

        if not force and status_row and status_row["status"] == "completed":
            return {
                "caseId": case_id,
                "locationId": location_id,
                "relativePath": loc["relative_path"],
                "status": "reused_completed",
                "sectionsProcessedNow": 0,
                "extractionsSavedNow": 0,
            }

        page_rows = conn.execute(
            """
            SELECT p.id AS page_id, p.page_number, p.folio_label, p.active_version_id, v.version_label
            FROM pages p
            JOIN transcription_versions v ON v.id = p.active_version_id
            WHERE p.blob_sha256 = ? AND p.status IN ('extracted_text', 'ocr_done', 'srt_loaded')
            ORDER BY p.page_number ASC
            """,
            (blob_sha,),
        ).fetchall()

        if not page_rows:
            return {
                "locationId": location_id,
                "relativePath": loc["relative_path"],
                "status": "no_extracted_pages",
                "sectionsProcessedNow": 0,
                "extractionsSavedNow": 0,
            }

        if page_strategy == "smart" and len(page_rows) > 24:
            page_rows = list(page_rows[:12]) + list(page_rows[-12:])

        if force:
            conn.execute(
                "DELETE FROM document_extractions WHERE case_id = ? AND blob_sha256 = ? AND extractor_mode = 'ai'",
                (case_id, blob_sha),
            )
            start_section = 1
        else:
            start_section = (status_row["last_section_done"] + 1) if status_row else 1

    total_sections = max(1, math.ceil(len(page_rows) / section_size))
    sections_processed_now = 0
    extractions_saved_now = 0
    paused = False

    for sec_idx in range(start_section, total_sections + 1):
        if stop_check and stop_check():
            paused = True
            break
        if max_sections is not None and sections_processed_now >= max_sections:
            break

        chunk_start = (sec_idx - 1) * section_size
        chunk_pages = page_rows[chunk_start : chunk_start + section_size]

        page_meta_by_num: dict[int, dict[str, Any]] = {}
        section_blocks: list[str] = []

        with get_connection(db_path) as conn:
            for pr in chunk_pages:
                line_rows = conn.execute(
                    """
                    SELECT line_number, text
                    FROM transcription_lines
                    WHERE version_id = ?
                    ORDER BY line_number ASC
                    """,
                    (pr["active_version_id"],),
                ).fetchall()
                page_meta_by_num[pr["page_number"]] = {
                    "version_id": pr["active_version_id"],
                    "version_label": pr["version_label"],
                    "folio": pr["folio_label"],
                }
                lines_str = "\n".join(f"[L{r['line_number']}] {r['text']}" for r in line_rows)
                section_blocks.append(
                    f"=== PÁGINA {pr['page_number']} ({pr['version_label']}) ===\n{lines_str}"
                )

        user_prompt = (
            f"DOCUMENTO: {loc['relative_path']}\n"
            f"CUADERNO / ETAPA: {stage}\n"
            f"SECCIÓN {sec_idx} de {total_sections}\n\n"
            + "\n\n".join(section_blocks)
        )

        output = client.generate_structured(
            system_instruction=ANALYST_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            response_schema=SectionAnalysisOutput,
            preferred_provider=preferred_provider,
            temperature=0.0,
        )

        now_iso = _utc_now()
        provider_model = f"{getattr(client, 'last_used_provider', 'llm')}/{getattr(client, 'last_used_model', 'model')}"

        # 1. Validar tramos en lectura y crear citas persistentes fuera de la transacción de escritura
        #    (evita auto-bloqueo 'database is locked' cuando hay 2+ actuaciones en la misma sección)
        prepared_records: list[tuple[ExtractedActuacion, str]] = []
        snapped_items: list[tuple[ExtractedActuacion, int, int, int, str]] = []
        with get_connection(db_path) as read_conn:
            for act in output.actuaciones:
                meta = page_meta_by_num.get(act.page)
                if meta is None:
                    continue
                ok, adj_start, adj_end, stored_span = _snap_citation_span_deterministically(
                    conn=read_conn,
                    version_id=meta["version_id"],
                    line_start=act.line_start,
                    line_end=act.line_end,
                    quoted_text=act.quoted_text,
                )
                if not stored_span:
                    continue
                quote_to_store = act.quoted_text.strip() if ok else stored_span
                snapped_items.append((act, meta["version_id"], adj_start, adj_end, quote_to_store))

        for act, version_id, adj_start, adj_end, quote_to_store in snapped_items:
            cit = create_citation(
                location_id=location_id,
                page_number=act.page,
                line_start=adj_start,
                line_end=adj_end,
                version_id=version_id,
                quoted_text=quote_to_store,
                speaker=act.actor,
                source_role=(
                    "Documento original"
                    if act.is_original_source
                    else "Mención en antecedentes"
                ),
                db_path=db_path,
            )
            prepared_records.append((act, cit["id"]))

        # 2. Checkpoint atómico de la sección: actuaciones + limpieza determinista + progreso
        with get_connection(db_path) as conn:
            for act, citation_id in prepared_records:
                ev_key = normalize_event_key(act.event_key)
                conn.execute(
                    """
                    INSERT INTO document_extractions (
                        case_id, location_id, blob_sha256, section_index, event_key,
                        event_date, date_label, date_certainty, document_date, stage,
                        actor, action_type, title, summary, property_ref,
                        is_original_source, citation_id, extractor_mode, provider_model, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ai', ?, ?)
                    ON CONFLICT(case_id, blob_sha256, section_index, event_key) DO UPDATE SET
                        event_date = excluded.event_date,
                        date_label = excluded.date_label,
                        date_certainty = excluded.date_certainty,
                        document_date = excluded.document_date,
                        actor = excluded.actor,
                        action_type = excluded.action_type,
                        title = excluded.title,
                        summary = excluded.summary,
                        property_ref = excluded.property_ref,
                        is_original_source = excluded.is_original_source,
                        citation_id = excluded.citation_id,
                        provider_model = excluded.provider_model
                    """,
                    (
                        case_id,
                        location_id,
                        blob_sha,
                        sec_idx,
                        ev_key,
                        act.event_date,
                        act.date_label,
                        act.date_certainty,
                        act.document_date,
                        stage,
                        act.actor,
                        act.action_type,
                        act.title.strip(),
                        act.summary.strip(),
                        act.property_ref,
                        1 if act.is_original_source else 0,
                        citation_id,
                        provider_model,
                        now_iso,
                    ),
                )
                extractions_saved_now += 1

            is_done = sec_idx >= total_sections
            if is_done:
                # Reemplazar semillas heurísticas obsoletas para este documento si ya produjo extracciones IA
                ai_count = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM document_extractions WHERE case_id = ? AND blob_sha256 = ? AND extractor_mode = 'ai'",
                    (case_id, blob_sha),
                ).fetchone()["cnt"]
                if ai_count > 0:
                    conn.execute(
                        "DELETE FROM document_extractions WHERE case_id = ? AND blob_sha256 = ? AND extractor_mode = 'deterministic'",
                        (case_id, blob_sha),
                    )

            conn.execute(
                """
                INSERT INTO document_analysis_status (
                    case_id, blob_sha256, location_id, status, last_section_done,
                    total_sections, mode, error_message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'ai', NULL, ?)
                ON CONFLICT(case_id, blob_sha256) DO UPDATE SET
                    status = excluded.status,
                    last_section_done = excluded.last_section_done,
                    total_sections = excluded.total_sections,
                    mode = 'ai',
                    error_message = NULL,
                    updated_at = excluded.updated_at
                """,
                (
                    case_id,
                    blob_sha,
                    location_id,
                    "completed" if is_done else "in_progress",
                    sec_idx,
                    total_sections,
                    now_iso,
                ),
            )
            sections_processed_now += 1
            if on_section_done:
                on_section_done(sec_idx, total_sections, loc["relative_path"])

    last_done = start_section + sections_processed_now - 1
    if paused and last_done < total_sections:
        final_status = "paused"
    elif last_done >= total_sections:
        final_status = "completed"
    else:
        final_status = "in_progress"
    return {
        "caseId": case_id,
        "locationId": location_id,
        "relativePath": loc["relative_path"],
        "status": final_status,
        "lastSectionDone": last_done,
        "totalSections": total_sections,
        "sectionsProcessedNow": sections_processed_now,
        "extractionsSavedNow": extractions_saved_now,
        "paused": paused,
    }


def run_ai_analysis_batch(
    case_id: str = "extincion-dominio-01",
    *,
    preset: Literal["phase1", "all"] = "phase1",
    cuaderno: Optional[str] = None,
    section_size: int = 6,
    page_strategy: Literal["full", "smart"] = "smart",
    preferred_provider: str = "auto",
    force: bool = False,
    max_documents: Optional[int] = None,
    pace_seconds: float = 0.0,
    rebuild_every: int = 5,
    stop_check: Optional[Callable[[], bool]] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    llm_client: Optional[MultiProviderLLMClient] = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """
    Ejecuta el Analista IA en lote (reanudable) sobre las piezas clave (Fase 1),
    todos los documentos pendientes (Fase 2 / preset='all') o un cuaderno específico,
    reconstruyendo la cronología periódicamente y al finalizar.
    """
    from app.services.agents.chronicler import rebuild_timeline_and_markdown

    client = llm_client or MultiProviderLLMClient()
    targets = list_phase1_key_locations(case_id=case_id, cuaderno=cuaderno, preset=preset, db_path=db_path)
    pending = targets if force else [t for t in targets if not t["alreadyCompleted"]]
    if max_documents is not None:
        pending = pending[:max_documents]

    total = len(pending)
    completed_now = 0
    reused = len(targets) - len([t for t in targets if not t["alreadyCompleted"]])
    extractions_total = 0
    errors: list[dict[str, str]] = []
    paused = False
    dirty_since_rebuild = 0

    for idx, item in enumerate(pending, start=1):
        if stop_check and stop_check():
            paused = True
            break

        rel = item["relativePath"]
        if on_progress:
            on_progress(idx - 1, max(total, 1), f"Analizando ({idx}/{total}): {item['fileName']}")

        def _sec_cb(sec_done: int, sec_total: int, path: str, _i: int = idx, _fn: str = item["fileName"]) -> None:
            if on_progress:
                on_progress(_i - 1, max(total, 1), f"Analizando ({_i}/{total}): {_fn} · sec {sec_done}/{sec_total}")
            if pace_seconds > 0 and getattr(client, "last_used_provider", "") == "gemini":
                time.sleep(pace_seconds)

        try:
            res = analyze_document_with_ai(
                location_id=item["locationId"],
                section_size=section_size,
                page_strategy=page_strategy,
                preferred_provider=preferred_provider,
                force=force,
                stop_check=stop_check,
                on_section_done=_sec_cb,
                llm_client=client,
                db_path=db_path,
            )
            extractions_total += int(res.get("extractionsSavedNow") or 0)
            dirty_since_rebuild += 1
            if res.get("paused"):
                paused = True
                rebuild_timeline_and_markdown(case_id=case_id, db_path=db_path)
                dirty_since_rebuild = 0
                break
            if res.get("status") in ("completed", "reused_completed", "no_extracted_pages"):
                completed_now += 1
            if dirty_since_rebuild >= max(1, rebuild_every):
                rebuild_timeline_and_markdown(case_id=case_id, db_path=db_path)
                dirty_since_rebuild = 0
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {str(exc)[:220]}"
            errors.append({"relativePath": rel, "error": err_msg})
            with get_connection(db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO document_analysis_status (
                        case_id, blob_sha256, location_id, status, last_section_done,
                        total_sections, mode, error_message, updated_at
                    ) VALUES (?, ?, ?, 'error', 0, 1, 'ai', ?, ?)
                    ON CONFLICT(case_id, blob_sha256) DO UPDATE SET
                        status = 'error',
                        error_message = excluded.error_message,
                        updated_at = excluded.updated_at
                    """,
                    (case_id, item["blobSha256"], item["locationId"], err_msg, _utc_now()),
                )

    if total == 0 or dirty_since_rebuild > 0:
        rebuild_timeline_and_markdown(case_id=case_id, db_path=db_path)

    return {
        "caseId": case_id,
        "preset": preset,
        "cuaderno": cuaderno,
        "totalTargets": len(targets),
        "queuedNow": total,
        "alreadyCompletedBefore": reused,
        "completedNow": completed_now,
        "extractionsSavedNow": extractions_total,
        "errors": errors,
        "paused": paused,
    }


def seed_pilot_extractions_deterministic(
    case_id: str = "extincion-dominio-01",
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """
    Extrae actuaciones base verificables 100% deterministas (sin gastar tokens LLM) de las piezas piloto
    ya extraídas (121Sentencia.pdf y C08TribunalApelacionSentencia), fijando citas verificadas sobre v1.
    """
    saved = 0
    docs_seen = 0
    now_iso = _utc_now()

    with get_connection(db_path) as conn:
        pilot_locs = conn.execute(
            """
            SELECT *
            FROM file_locations
            WHERE case_id = ? AND missing_on_disk = 0 AND extension = '.pdf'
              AND (lower(file_name) = '121sentencia.pdf' OR cuaderno_name = 'C08TribunalApelacionSentencia')
            ORDER BY relative_path ASC
            """,
            (case_id,),
        ).fetchall()

    for loc in pilot_locs:
        with get_connection(db_path) as conn:
            first_page = conn.execute(
                """
                SELECT p.page_number, p.active_version_id
                FROM pages p
                WHERE p.blob_sha256 = ? AND p.status IN ('extracted_text', 'ocr_done')
                ORDER BY p.page_number ASC
                LIMIT 1
                """,
                (loc["blob_sha256"],),
            ).fetchone()
            if first_page is None:
                continue

            lines = conn.execute(
                "SELECT line_number, text FROM transcription_lines WHERE version_id = ? ORDER BY line_number ASC LIMIT 35",
                (first_page["active_version_id"],),
            ).fetchall()
            if not lines:
                continue

        docs_seen += 1
        full_top = " ".join(r["text"] for r in lines)
        event_date, date_label = _detect_date_in_text(full_top)
        stage = f"{loc['instance_name'] or 'Expediente'} · {loc['cuaderno_name'] or ''}".strip(" ·")
        fname_lower = loc["file_name"].lower()

        if "121sentencia" in fname_lower:
            event_key = "sentencia_primera_instancia"
            actor = "Juzgado Especializado de Extinción de Dominio"
            action_type = "decision"
            title = "Sentencia de primera instancia (121Sentencia.pdf · 146 páginas)"
            summary = (
                "Providencia de fondo de primera instancia indexada completamente (146/146 págs con texto nativo). "
                "Contiene antecedentes, pretensiones de la Fiscalía, intervenciones de afectados y parte resolutiva."
            )
            cite_end = min(len(lines), 6)
        elif "avoca" in fname_lower and "comunica" not in fname_lower and "telegrama" not in fname_lower:
            event_key = "auto_avoca_conocimiento_tribunal"
            actor = "Tribunal Superior — Sala de Extinción de Dominio"
            action_type = "decision"
            title = f"Auto que avoca conocimiento del recurso de apelación ({loc['file_name']})"
            summary = "El despacho de segunda instancia avoca conocimiento de la apelación contra la sentencia de primer grado."
            cite_end = min(len(lines), 10)
        elif "pasodespacho" in fname_lower or "reparto" in fname_lower:
            event_key = normalize_event_key(Path(loc["file_name"]).stem)
            actor = "Secretaría del Tribunal"
            action_type = "tramite"
            title = f"Reparto / paso al despacho en apelación ({loc['file_name']})"
            summary = "Registro secretarial de adjudicación y paso al despacho del recurso de apelación de sentencia."
            cite_end = min(len(lines), 12)
        elif "peticion" in fname_lower or "poder" in fname_lower:
            event_key = normalize_event_key(Path(loc["file_name"]).stem)
            actor = "Apoderado / Parte procesal"
            action_type = "peticion"
            title = f"Petición o poder radicado ante el Tribunal ({loc['file_name']})"
            summary = "Solicitud de acceso, link o reconocimiento de personería en trámite de segunda instancia."
            cite_end = min(len(lines), 8)
        elif "respuesta" in fname_lower or "requiere" in fname_lower or "trazabilidad" in fname_lower:
            event_key = normalize_event_key(Path(loc["file_name"]).stem)
            actor = "Despacho / Secretaría del Tribunal"
            action_type = "tramite"
            title = f"Respuesta o requerimiento secretarial ({loc['file_name']})"
            summary = "Actuación de respuesta, requerimiento o trazabilidad de envío en el cuaderno C08."
            cite_end = min(len(lines), 8)
        else:
            event_key = normalize_event_key(Path(loc["file_name"]).stem)
            actor = "Despacho / Secretaría"
            action_type = "tramite"
            title = f"Actuación documentada ({loc['file_name']})"
            summary = "Pieza incorporada al cuaderno de segunda instancia (C08TribunalApelacionSentencia)."
            cite_end = min(len(lines), 6)

        cite_start = 1
        cit = create_citation(
            location_id=loc["id"],
            page_number=first_page["page_number"],
            line_start=cite_start,
            line_end=cite_end,
            version_id=first_page["active_version_id"],
            speaker=actor,
            source_role="Documento original",
            db_path=db_path,
        )

        with get_connection(db_path) as conn:
            conn.execute(
                """
                INSERT INTO document_extractions (
                    case_id, location_id, blob_sha256, section_index, event_key,
                    event_date, date_label, date_certainty, document_date, stage,
                    actor, action_type, title, summary, property_ref,
                    is_original_source, citation_id, extractor_mode, provider_model, created_at
                ) VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 1, ?, 'deterministic', 'pymupdf-rules', ?)
                ON CONFLICT(case_id, blob_sha256, section_index, event_key) DO UPDATE SET
                    event_date = excluded.event_date,
                    date_label = excluded.date_label,
                    date_certainty = excluded.date_certainty,
                    title = excluded.title,
                    summary = excluded.summary,
                    citation_id = excluded.citation_id
                """,
                (
                    case_id,
                    loc["id"],
                    loc["blob_sha256"],
                    event_key,
                    event_date,
                    date_label or "Fecha por confirmar en el documento",
                    "confirmada" if event_date else "incierta",
                    event_date,
                    stage,
                    actor,
                    action_type,
                    title,
                    summary,
                    cit["id"],
                    now_iso,
                ),
            )
            saved += 1

    return {"caseId": case_id, "documentsInspected": docs_seen, "extractionsSaved": saved}
