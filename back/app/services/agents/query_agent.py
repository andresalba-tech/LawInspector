from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app.config import DB_PATH, get_configured_llm_targets, get_gemini_model, get_gemini_verifier_model
from app.db.database import get_connection
from app.services.agents.retriever import (
    build_case_overview_context,
    extract_search_terms,
    format_sources_for_prompt,
    is_overview_query,
    retrieve_evidence_pages,
    retrieve_overview_evidence_pages,
)
from app.services.citations import create_citation, verify_span_deterministically
from app.services.llm import MultiProviderLLMClient


class ClaimCitationRef(BaseModel):
    source_id: str = Field(..., description="ID exacto de la fuente (ej. S1, S2).")
    line_start: int = Field(..., ge=1, description="Número de línea inicial exacto [L#].")
    line_end: int = Field(..., ge=1, description="Número de línea final exacto [L#].")
    quoted_text: str = Field(
        ...,
        description="Cita literal breve copiada exactamente de las líneas line_start..line_end.",
    )
    speaker: str = Field(
        ...,
        description="Quién habla o emite el texto (ej. Fiscalía, Defensa, Juzgado, Tribunal, Declarante).",
    )
    source_role: str = Field(
        ...,
        description="Naturaleza del pasaje (ej. Decisión original (parte resolutiva), Mención en antecedentes, Petición de parte, Subtítulo automático .srt).",
    )


class AnswerClaim(BaseModel):
    statement: str = Field(
        ...,
        description="Afirmación factual clara y precisa en español sencillo, sin inventar datos ausentes.",
    )
    citations: list[ClaimCitationRef] = Field(
        default_factory=list,
        description="Lista de citas exactas que respaldan esta afirmación.",
    )


class QueryAgentDraft(BaseModel):
    claims: list[AnswerClaim] = Field(
        ...,
        description="Lista ordenada de afirmaciones que responden la pregunta con citas.",
    )
    coverage_note: str = Field(
        ...,
        description="Resumen transparente de qué piezas se consultaron, qué falta por documentar y cualquier discrepancia entre fuentes.",
    )


class ClaimVerificationItem(BaseModel):
    claim_index: int = Field(..., ge=0)
    verdict: Literal["supported", "partial", "unsupported"]
    speaker_accurate: bool
    reason: str = Field(..., description="Explicación breve en español de la auditoría.")


class SemanticVerificationReport(BaseModel):
    verdicts: list[ClaimVerificationItem]


QUERY_AGENT_SYSTEM_PROMPT = """Eres el Agente de Consultas de LawInspector, un asistente jurídico riguroso para analizar expedientes judiciales colombianos.

REGLAS ESTRICTAS:
1. Responde ÚNICAMENTE con base en las FUENTES (S1, S2, ...) entregadas en el mensaje. Nunca inventes hechos, fechas, radicados, matrículas ni decisiones que no consten en las líneas entregadas.
2. Distingue con precisión QUIÉN habla (Fiscalía, Defensa, Afectado, Juzgado, Tribunal, Secretaría, Declarante) y si el pasaje es la DECISIÓN ORIGINAL (parte resolutiva) o solo una MENCIÓN EN ANTECEDENTES o una PETICIÓN DE PARTE.
3. Jamás afirmes que el juzgado o tribunal concedió/negó una petición si solo tienes el texto de la solicitud; en ese caso indica exactamente qué se localizó y que no consta la decisión en los pasajes revisados.
4. Si dos fuentes discrepan (p. ej. fechas, áreas o linderos), presenta ambas con sus respectivas citas sin elegir arbitrariamente.
5. En descripciones de inmuebles, no concluyas que dos predios o porciones coinciden por el solo hecho de compartir matrícula de mayor extensión; compara los pasajes disponibles.
6. En cada cita, usa el source_id exacto (S1, S2...), los números de línea exactos [L#] que aparecen en la fuente, y copia una frase breve LITERAL (quoted_text) de esas líneas.
7. En coverage_note indica qué documentos/páginas respaldan la respuesta y qué quedó fuera o sin evidencia suficiente.
8. Redacta en español claro, sobrio y fácil de leer para alguien no abogado."""


VERIFIER_SYSTEM_PROMPT = """Eres un auditor jurídico independiente (Capa 2 de verificación). Tu trabajo es revisar si cada afirmación redactada por el asistente está REALMENTE sustentada por el texto literal de las citas recuperadas de la base de datos.

Evalúa cada afirmación con rigor:
- "supported": el texto literal y su contexto demuestran claramente la afirmación, y el actor/voz (quién habla) y tipo de acto (petición vs decisión) son exactos.
- "partial": el pasaje guarda relación, pero la afirmación omite un matiz importante, mezcla una mención en antecedentes como si fuera documento original, o extrapola ligeramente.
- "unsupported": el pasaje NO sustenta la afirmación, atribuye mal quién habla, o convierte una petición en una decisión judicial sin respaldo.

Sé estricto, breve y claro en español."""


def _snap_citation_span_deterministically(
    conn: sqlite3.Connection,
    version_id: int,
    line_start: int,
    line_end: int,
    quoted_text: str,
) -> tuple[bool, int, int, str]:
    """Capa 1 determinista: valida el tramo exacto y, si el LLM se desfasó ±2 líneas en la misma página, ajusta al tramo literal real."""
    if line_end < line_start:
        line_start, line_end = line_end, line_start

    ok, literal_span, _ = verify_span_deterministically(conn, version_id, line_start, line_end, quoted_text)
    if ok:
        return True, line_start, line_end, literal_span

    # Intentar ajuste determinista ±2 líneas en la misma página/versión si la cita literal sí existe ahí
    span_len = max(1, line_end - line_start + 1)
    for delta in (-1, 1, -2, 2):
        cand_start = max(1, line_start + delta)
        cand_end = cand_start + span_len - 1
        ok_adj, span_adj, _ = verify_span_deterministically(conn, version_id, cand_start, cand_end, quoted_text)
        if ok_adj:
            return True, cand_start, cand_end, span_adj

    # Intentar ampliar ±1 línea si la frase cruzó el borde de línea
    ok_wide, span_wide, _ = verify_span_deterministically(
        conn, version_id, max(1, line_start - 1), line_end + 1, quoted_text
    )
    if ok_wide:
        return True, max(1, line_start - 1), line_end + 1, span_wide

    # No coincide literalmente: devolver el texto real almacenado de esas líneas (nunca mostrar texto inventado)
    _, stored_span, _ = verify_span_deterministically(conn, version_id, line_start, line_end, None)
    return False, line_start, line_end, stored_span


def get_chat_status(case_id: str = "extincion-dominio-01", db_path: Path = DB_PATH) -> dict[str, Any]:
    targets = get_configured_llm_targets()
    unique_providers = list(dict.fromkeys(t["provider"] for t in targets))
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(DISTINCT p.id) AS extracted_pages,
                (SELECT COUNT(*) FROM lines_fts) AS indexed_lines
            FROM pages p
            JOIN file_locations l ON l.blob_sha256 = p.blob_sha256
            WHERE l.case_id = ? AND p.active_version_id IS NOT NULL
            """,
            (case_id,),
        ).fetchone()
    return {
        "provider": targets[0]["provider"] if targets else "none",
        "configured": len(targets) > 0,
        "model": targets[0]["model"] if targets else get_gemini_model(),
        "verifierModel": get_gemini_verifier_model(),
        "providers": unique_providers,
        "targets": [{"provider": t["provider"], "model": t["model"]} for t in targets],
        "extractedPages": row["extracted_pages"] if row else 0,
        "indexedLines": row["indexed_lines"] if row else 0,
    }


def answer_question(
    question: str,
    case_id: str = "extincion-dominio-01",
    scope: str = "all",
    strict_mode: bool = False,
    preferred_provider: str = "auto",
    llm_client: Optional[MultiProviderLLMClient] = None,
    db_path: Path = DB_PATH,
) -> dict[str, Any]:
    """Ejecuta el pipeline completo del Hito 3: recuperación (panorámica o FTS5) → LLM (con failover) → Capa 1 Python → (opcional) Capa 2 IA."""
    client = llm_client or MultiProviderLLMClient()
    overview_mode = is_overview_query(question) or not extract_search_terms(question)
    overview_context = ""

    if overview_mode:
        sources = retrieve_overview_evidence_pages(
            question=question, case_id=case_id, scope=scope, max_pages=8, db_path=db_path
        )
        overview_context = build_case_overview_context(case_id=case_id, scope=scope, db_path=db_path)
    else:
        sources = retrieve_evidence_pages(
            question=question, case_id=case_id, scope=scope, max_pages=8, db_path=db_path
        )

    mode_label = "panorámica" if overview_mode else "FTS5"
    print(
        f"[LawInspector] Consulta ({mode_label}): {question[:80]!r} | páginas recuperadas: {len(sources)}",
        flush=True,
    )

    if not sources:
        return {
            "mode": "ai",
            "queryMode": "overview" if overview_mode else "focused",
            "strictMode": strict_mode,
            "model": client.default_model,
            "segments": [
                {
                    "text": f"No encontré pasajes indexados relacionados con «{question}» dentro del alcance seleccionado.",
                }
            ],
            "citations": {},
            "coverageNote": (
                "No se recuperaron líneas candidatas en SQLite FTS5. Verifica si ya ejecutaste "
                "«Procesar expediente» en Documentos o si la información está en páginas aún pendientes de OCR."
            ),
            "verification": {
                "layer1Checked": 0,
                "layer1Verified": 0,
                "layer2Ran": False,
                "layer2Supported": 0,
                "layer2Flagged": 0,
                "claimVerdicts": [],
            },
        }

    sources_by_id = {s["sourceId"]: s for s in sources}
    evidence_text = format_sources_for_prompt(sources)

    if overview_mode:
        user_prompt = (
            f"PREGUNTA GENERAL / PANORÁMICA DEL USUARIO:\n{question}\n\n"
            f"ALCANCE SOLICITADO: {scope}\n\n"
            f"{overview_context}\n\n"
            f"FUENTES PRIMARIAS SELECCIONADAS DEL EXPEDIENTE (ÚNICAS CITABLES COMO S1..Sn):\n{evidence_text}\n\n"
            "INSTRUCCIONES PARA RESPUESTA PANORÁMICA:\n"
            "- Reconstruye la historia procesal en orden cronológico claro y lenguaje sencillo: "
            "(1) inicio y pretensiones de la Fiscalía, (2) defensas/oposiciones relevantes si constan, "
            "(3) qué resolvió la sentencia de primera instancia, (4) recurso de apelación y actuaciones en segunda instancia, "
            "y (5) última actuación documentada y estado actual.\n"
            "- Cada afirmación factual debe citar exclusivamente las fuentes S1..Sn entregadas con sus números de línea exactos [L#] y frase literal.\n"
            "- Usa el MAPA ESTRUCTURAL solo para dimensionar cuántos cuadernos, archivos y páginas existen en total en coverage_note, "
            "sin inventar citas ni fechas que no aparezcan literalmente en S1..Sn."
        )
    else:
        user_prompt = (
            f"PREGUNTA DEL USUARIO:\n{question}\n\n"
            f"ALCANCE SOLICITADO: {scope}\n\n"
            f"FUENTES RECUPERADAS DEL EXPEDIENTE:\n{evidence_text}\n\n"
            "Responde usando únicamente estas fuentes y cita los números de línea exactos [L#]."
        )

    draft = client.generate_structured(
        system_instruction=QUERY_AGENT_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        response_schema=QueryAgentDraft,
        preferred_provider=preferred_provider,
        temperature=0.0,
    )

    # === CAPA 1: Validación determinista en Python (SIEMPRE activa) ===
    citations_map: dict[str, dict[str, Any]] = {}
    citation_dedup: dict[tuple[int, int, int, int, int], tuple[str, int]] = {}
    next_marker = 1
    layer1_checked = 0
    layer1_verified = 0

    validated_claims: list[dict[str, Any]] = []

    for claim_idx, claim in enumerate(draft.claims):
        claim_refs: list[dict[str, Any]] = []
        for ref in claim.citations:
            src = sources_by_id.get(ref.source_id.strip().upper())
            if src is None:
                # Fuente inexistente: descartada deterministamente
                layer1_checked += 1
                continue

            layer1_checked += 1
            with get_connection(db_path) as conn:
                is_literal_ok, adj_start, adj_end, stored_text = _snap_citation_span_deterministically(
                    conn=conn,
                    version_id=src["versionId"],
                    line_start=ref.line_start,
                    line_end=ref.line_end,
                    quoted_text=ref.quoted_text,
                )

            if not stored_text:
                continue

            dedup_key = (src["locationId"], src["versionId"], src["page"], adj_start, adj_end)
            if dedup_key in citation_dedup:
                cit_id, marker = citation_dedup[dedup_key]
                if citations_map[cit_id]["verified"]:
                    layer1_verified += 1
                claim_refs.append({"citationId": cit_id, "marker": marker})
                continue

            # Guardar cita persistente; la vista previa usa siempre texto almacenado en SQLite
            quote_to_store = ref.quoted_text.strip() if is_literal_ok else stored_text
            created = create_citation(
                location_id=src["locationId"],
                page_number=src["page"],
                line_start=adj_start,
                line_end=adj_end,
                version_id=src["versionId"],
                quoted_text=quote_to_store,
                speaker=ref.speaker,
                source_role=ref.source_role,
                db_path=db_path,
            )
            # Reflejar el resultado determinista real (si no coincidió el quoted_text original del LLM, marcar verified=False)
            if not is_literal_ok:
                created["verified"] = False
            else:
                layer1_verified += 1

            marker = next_marker
            next_marker += 1
            citation_dedup[dedup_key] = (created["id"], marker)
            citations_map[created["id"]] = created
            claim_refs.append({"citationId": created["id"], "marker": marker})

        validated_claims.append(
            {
                "index": claim_idx,
                "statement": claim.statement.strip(),
                "refs": claim_refs,
            }
        )

    # === CAPA 2: Revisión semántica por IA (solo si Modo estricto está activo) ===
    claim_verdicts: list[dict[str, Any]] = []
    verdict_by_index: dict[int, dict[str, Any]] = {}
    layer2_ran = False
    layer2_supported = 0
    layer2_flagged = 0

    if strict_mode and validated_claims:
        audit_blocks: list[str] = []
        for vc in validated_claims:
            cites_desc = []
            for ref in vc["refs"]:
                cit = citations_map[ref["citationId"]]
                cites_desc.append(
                    f"  - Cita [{ref['marker']}] ({cit['relativePath']} · p.{cit['page']} · "
                    f"L{cit['lineStart']}-{cit['lineEnd']} · {cit['speaker']} · {cit['sourceRole']}):\n"
                    f"    Texto real almacenado: «{cit['quote']}»"
                )
            cites_str = "\n".join(cites_desc) if cites_desc else "  - (SIN CITAS VÁLIDAS)"
            audit_blocks.append(
                f"AFIRMACIÓN #{vc['index']}: {vc['statement']}\nRESPALDO LITERAL EN SQLITE:\n{cites_str}"
            )

        verifier_prompt = (
            f"PREGUNTA ORIGINAL: {question}\n\n"
            "AUDITA CADA AFIRMACIÓN CONTRA SU RESPALDO REAL EN SQLITE:\n\n"
            + "\n\n".join(audit_blocks)
        )
        ver_report = client.generate_structured(
            system_instruction=VERIFIER_SYSTEM_PROMPT,
            user_prompt=verifier_prompt,
            response_schema=SemanticVerificationReport,
            preferred_provider=preferred_provider,
            temperature=0.0,
        )
        layer2_ran = True
        for item in ver_report.verdicts:
            entry = {
                "claimIndex": item.claim_index,
                "verdict": item.verdict,
                "speakerAccurate": item.speaker_accurate,
                "reason": item.reason,
            }
            claim_verdicts.append(entry)
            verdict_by_index[item.claim_index] = entry
            if item.verdict == "supported" and item.speaker_accurate:
                layer2_supported += 1
            else:
                layer2_flagged += 1

    # Construir segmentos listos para ChatPage.jsx (conservando el formato exacto de [1], [2]...)
    segments: list[dict[str, Any]] = []
    for idx, vc in enumerate(validated_claims):
        prefix = "\n\n" if idx > 0 else ""
        segments.append({"text": f"{prefix}{vc['statement']}"})
        for ref in vc["refs"]:
            segments.append({"citationId": ref["citationId"], "marker": ref["marker"]})
        verdict = verdict_by_index.get(vc["index"])
        if verdict and (verdict["verdict"] != "supported" or not verdict["speakerAccurate"]):
            segments.append(
                {
                    "warning": f"Alerta Capa 2 ({verdict['verdict']}): {verdict['reason']}",
                }
            )

    consulted_files = sorted({s["relativePath"] for s in sources})
    coverage_suffix = f" (Fuentes consultadas: {len(sources)} páginas en {len(consulted_files)} archivos)."

    fallback_events = getattr(client, "fallback_events", [])
    return {
        "mode": "ai",
        "queryMode": "overview" if overview_mode else "focused",
        "strictMode": strict_mode,
        "provider": getattr(client, "last_used_provider", "gemini"),
        "model": getattr(client, "last_used_model", get_gemini_model()),
        "fallbackUsed": len(fallback_events) > 0,
        "fallbackEvents": fallback_events,
        "segments": segments,
        "citations": citations_map,
        "coverageNote": f"{draft.coverage_note.strip()}{coverage_suffix}",
        "verification": {
            "layer1Checked": layer1_checked,
            "layer1Verified": layer1_verified,
            "layer2Ran": layer2_ran,
            "layer2Supported": layer2_supported,
            "layer2Flagged": layer2_flagged,
            "claimVerdicts": claim_verdicts,
        },
    }
