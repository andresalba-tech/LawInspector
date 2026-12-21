from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

from app.config import DB_PATH
from app.db.database import get_connection

SPANISH_STOPWORDS = {
    "que", "qué", "cual", "cuál", "cuales", "cuáles", "quien", "quién", "quienes",
    "como", "cómo", "cuando", "cuándo", "donde", "dónde", "porque", "por", "para",
    "con", "sin", "sobre", "entre", "hasta", "desde", "hacia", "segun", "según",
    "del", "los", "las", "uno", "una", "unos", "unas", "este", "esta", "estos",
    "estas", "ese", "esa", "esos", "esas", "aquel", "aquella", "todo", "toda",
    "todos", "todas", "otro", "otra", "otros", "otras", "hay", "fue", "son",
    "era", "ser", "esta", "está", "estan", "están", "tiene", "tienen", "hizo",
    "puede", "pueden", "debe", "deben", "mas", "más", "menos", "muy", "tambien",
    "también", "pero", "sino", "aunque", "solo", "sólo", "cada", "aqui", "aquí",
    "alli", "allí", "caso", "expediente", "proceso", "archivo", "archivos",
    "documento", "documentos", "dime", "explica", "muestra", "indica", "dice",
}

LEGAL_EXPANSIONS: list[tuple[set[str], list[str]]] = [
    ({"pidio", "solicito", "pretension", "fiscalia"}, ["fiscalia", "pretension", "extincion", "demanda"]),
    ({"resolvio", "decidio", "fallo", "sentencia", "juzgado"}, ["resuelve", "primero", "segundo", "declara", "niega", "negar"]),
    ({"apelo", "apelacion", "tribunal", "segunda", "recurso"}, ["apelacion", "recurso", "avoca", "tribunal"]),
    ({"matricula", "inmueble", "predio", "linderos", "area", "porcion"}, ["matricula", "linderos", "predio", "inmueble", "porcion"]),
]

OVERVIEW_PHRASES: tuple[str, ...] = (
    "historia del",
    "historia de los",
    "historia que cuentan",
    "historia que cuenta",
    "historia completa",
    "historia general",
    "resumen general",
    "resumen completo",
    "resumen del",
    "resumen de los",
    "resumeme",
    "resume el",
    "resume los",
    "resume todo",
    "vision general",
    "vista general",
    "panorama general",
    "panorama del",
    "sintesis general",
    "sintesis del",
    "de que trata",
    "de que se trata",
    "que paso en el",
    "que paso con el caso",
    "que paso con el proceso",
    "cuentame la historia",
    "cuentame el caso",
    "cuentame todo",
    "explicame el caso",
    "explicame todo",
    "explicame de que trata",
    "que cuentan los documentos",
    "que dicen los documentos",
    "todos los documentos",
    "todo el expediente",
    "estado actual",
    "como va el proceso",
    "como va el caso",
    "en que va el proceso",
    "en que va el caso",
    "en que esta el proceso",
    "en que esta el caso",
    "cronologia general",
    "cronologia del",
    "linea de tiempo",
    "que hay en el expediente",
    "que contiene el expediente",
    "que documentos hay",
)

OVERVIEW_SINGLE_TOKENS: set[str] = {
    "historia",
    "resumen",
    "resumeme",
    "resume",
    "panorama",
    "sintesis",
    "cronologia",
    "cuentame",
    "explicame",
    "general",
    "completo",
    "completa",
    "todos",
    "todas",
    "cuentan",
    "cuenta",
    "trata",
    "actual",
    "estado",
    "paso",
    "pasado",
    "contiene",
    "dicen",
    "dame",
    "danos",
    "puedes",
    "podrias",
    "quiero",
    "saber",
    "necesito",
    "favor",
    "ver",
    "hacer",
    "hazme",
    "dime",
    "linea",
    "tiempo",
    "vision",
    "vista",
    "expedientes",
    "piezas",
    "archivos",
}


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def extract_search_terms(question: str) -> list[str]:
    normalized = _strip_accents(question).lower()
    raw_tokens = re.findall(r"[a-z0-9\-]+", normalized)
    terms: list[str] = []
    seen: set[str] = set()

    for tok in raw_tokens:
        if len(tok) < 3 or tok in SPANISH_STOPWORDS:
            continue
        if tok not in seen:
            seen.add(tok)
            terms.append(tok)

    term_set = set(terms)
    for triggers, extras in LEGAL_EXPANSIONS:
        if term_set & triggers:
            for ex in extras:
                if ex not in seen:
                    seen.add(ex)
                    terms.append(ex)

    return terms[:14]


def _query_grouped_candidates(
    conn,
    case_id: str,
    fts_or_expr: str,
    terms: list[str],
    scope: str,
    extension_filter: str,
    limit_pages: int,
) -> list[dict[str, Any]]:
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
            f.text AS line_text,
            v.version_label,
            p.folio_label,
            b.page_count,
            bm25(lines_fts) AS rank_score
        FROM lines_fts f
        JOIN file_locations l
          ON l.blob_sha256 = f.blob_sha256
         AND l.missing_on_disk = 0
         AND lower(l.extension) = ?
        JOIN cases c ON c.id = l.case_id
        JOIN transcription_versions v ON v.id = f.version_id
        JOIN pages p ON p.id = v.page_id
        LEFT JOIN file_blobs b ON b.sha256 = l.blob_sha256
        WHERE lines_fts MATCH ?
    """
    params: list[Any] = [extension_filter, fts_or_expr]

    if case_id and case_id.upper() != "ALL":
        sql += " AND l.case_id = ?"
        params.append(case_id)

    if scope and scope != "all":
        sql += " AND (l.instance_name = ? OR l.cuaderno_name = ?)"
        params.extend([scope, scope])

    sql += " ORDER BY rank_score ASC LIMIT 600"
    raw_hits = conn.execute(sql, params).fetchall()

    grouped: dict[tuple[int, int, int], dict[str, Any]] = {}
    for row in raw_hits:
        key = (row["location_id"], row["page_number"], row["version_id"])
        norm_line = _strip_accents(row["line_text"] or "").lower()
        matched_terms = {t for t in terms if t in norm_line}
        entry = grouped.get(key)
        if entry is None:
            grouped[key] = {
                "location_id": row["location_id"],
                "case_id": row["case_id"],
                "case_name": row["case_name"],
                "case_radicado": row["case_radicado"],
                "relative_path": row["relative_path"],
                "file_name": row["file_name"],
                "extension": row["extension"],
                "instance_name": row["instance_name"],
                "cuaderno_name": row["cuaderno_name"],
                "blob_sha256": row["blob_sha256"],
                "page_number": row["page_number"],
                "version_id": row["version_id"],
                "version_label": row["version_label"],
                "folio_label": row["folio_label"],
                "page_count": row["page_count"],
                "hit_count": 1,
                "matched_terms": matched_terms,
                "first_hit_line": row["line_number"],
                "last_hit_line": row["line_number"],
                "best_rank": row["rank_score"],
                "best_hit_line": row["line_number"],
            }
        else:
            entry["hit_count"] += 1
            entry["matched_terms"].update(matched_terms)
            entry["first_hit_line"] = min(entry["first_hit_line"], row["line_number"])
            entry["last_hit_line"] = max(entry["last_hit_line"], row["line_number"])
            if row["rank_score"] < entry["best_rank"]:
                entry["best_rank"] = row["rank_score"]
                entry["best_hit_line"] = row["line_number"]

    return sorted(
        grouped.values(),
        key=lambda e: (-len(e["matched_terms"]), -e["hit_count"], e["best_rank"]),
    )[:limit_pages]


def _extract_specific_non_overview_terms(question: str) -> list[str]:
    normalized = _strip_accents(question).lower()
    raw_tokens = re.findall(r"[a-z0-9\-]+", normalized)
    specific: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        if len(tok) < 3 or tok in SPANISH_STOPWORDS or tok in OVERVIEW_SINGLE_TOKENS:
            continue
        if tok not in seen:
            seen.add(tok)
            specific.append(tok)
    return specific


def is_overview_query(question: str) -> bool:
    """Detecta preguntas generales/panorámicas sobre todo el expediente o todos los documentos."""
    normalized = _strip_accents(question).lower()
    normalized_space = re.sub(r"\s+", " ", normalized).strip()

    for phrase in OVERVIEW_PHRASES:
        if phrase in normalized_space:
            return True

    raw_tokens = set(re.findall(r"[a-z0-9\-]+", normalized_space))
    strong_single = {"historia", "resumen", "resumeme", "panorama", "sintesis", "cronologia"}
    if raw_tokens & strong_single:
        specific = _extract_specific_non_overview_terms(question)
        if len(specific) <= 2:
            return True

    return False


def _build_location_scope_clause(case_id: str, scope: str, alias: str = "l") -> tuple[str, list[Any]]:
    clauses: list[str] = [f"{alias}.missing_on_disk = 0", f"{alias}.is_empty_dir = 0"]
    params: list[Any] = []
    if case_id and case_id.upper() != "ALL":
        clauses.append(f"{alias}.case_id = ?")
        params.append(case_id)
    if scope and scope != "all":
        clauses.append(f"({alias}.instance_name = ? OR {alias}.cuaderno_name = ?)")
        params.extend([scope, scope])
    return " AND ".join(clauses), params


def _load_source_for_page(
    conn,
    *,
    location_id: int,
    page_number: int,
    source_id: str,
    hit_count: int = 1,
    center_line: int | None = None,
    max_lines_per_srt_window: int = 36,
) -> dict[str, Any] | None:
    row = conn.execute(
        """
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
            l.blob_sha256,
            p.page_number,
            p.folio_label,
            p.active_version_id AS version_id,
            v.version_label,
            b.page_count
        FROM file_locations l
        JOIN cases c ON c.id = l.case_id
        JOIN pages p ON p.blob_sha256 = l.blob_sha256 AND p.page_number = ?
        JOIN transcription_versions v ON v.id = p.active_version_id
        LEFT JOIN file_blobs b ON b.sha256 = l.blob_sha256
        WHERE l.id = ? AND p.active_version_id IS NOT NULL
        LIMIT 1
        """,
        (page_number, location_id),
    ).fetchone()
    if row is None:
        return None

    is_srt = (row["extension"] or "").lower() == ".srt"
    display_path = row["relative_path"]
    if is_srt:
        paired = conn.execute(
            "SELECT relative_path FROM file_locations WHERE case_id = ? AND paired_srt_path = ? LIMIT 1",
            (row["case_id"], row["relative_path"]),
        ).fetchone()
        if paired:
            display_path = paired["relative_path"]

    if is_srt:
        center = center_line or 1
        win_start = max(1, center - 12)
        win_end = win_start + max_lines_per_srt_window
        line_rows = conn.execute(
            """
            SELECT line_number, text, timestamp_start, timestamp_end
            FROM transcription_lines
            WHERE version_id = ? AND line_number BETWEEN ? AND ?
            ORDER BY line_number ASC
            """,
            (row["version_id"], win_start, win_end),
        ).fetchall()
    else:
        line_rows = conn.execute(
            """
            SELECT line_number, text, timestamp_start, timestamp_end
            FROM transcription_lines
            WHERE version_id = ?
            ORDER BY line_number ASC
            """,
            (row["version_id"],),
        ).fetchall()

    if not line_rows:
        return None

    lines = [
        {
            "number": lr["line_number"],
            "text": lr["text"],
            "timestampStart": lr["timestamp_start"],
            "timestampEnd": lr["timestamp_end"],
        }
        for lr in line_rows
    ]

    return {
        "sourceId": source_id,
        "caseId": row["case_id"],
        "caseName": row["case_name"],
        "caseRadicado": row["case_radicado"],
        "locationId": row["location_id"],
        "relativePath": display_path,
        "sourcePath": row["relative_path"],
        "fileType": "video" if is_srt else "pdf",
        "instanceName": row["instance_name"],
        "cuadernoName": row["cuaderno_name"],
        "page": row["page_number"],
        "totalPages": row["page_count"] or 1,
        "versionId": row["version_id"],
        "versionLabel": row["version_label"],
        "folio": row["folio_label"],
        "hitCount": hit_count,
        "lines": lines,
    }


def _find_first_readable_page(conn, blob_sha256: str) -> int | None:
    row = conn.execute(
        """
        SELECT page_number
        FROM pages
        WHERE blob_sha256 = ? AND active_version_id IS NOT NULL AND char_count >= 40
        ORDER BY page_number ASC
        LIMIT 1
        """,
        (blob_sha256,),
    ).fetchone()
    if row:
        return int(row["page_number"])
    fallback = conn.execute(
        """
        SELECT page_number
        FROM pages
        WHERE blob_sha256 = ? AND active_version_id IS NOT NULL
        ORDER BY page_number ASC
        LIMIT 1
        """,
        (blob_sha256,),
    ).fetchone()
    return int(fallback["page_number"]) if fallback else None


def _find_resolutiva_page(conn, blob_sha256: str, total_pages: int) -> int | None:
    """Encuentra la página de parte resolutiva ('RESUELVE' o 'R E S U E L V E' o 'PRIMERO:') hacia el final de una sentencia."""
    start_pg = max(1, total_pages - 15)
    rows = conn.execute(
        """
        SELECT p.page_number, tl.text
        FROM pages p
        JOIN transcription_lines tl ON tl.version_id = p.active_version_id
        WHERE p.blob_sha256 = ? AND p.page_number >= ? AND p.active_version_id IS NOT NULL
        ORDER BY p.page_number ASC, tl.line_number ASC
        """,
        (blob_sha256, start_pg),
    ).fetchall()

    primero_page: int | None = None
    for r in rows:
        compact = re.sub(r"\s+", "", _strip_accents(r["text"] or "").lower())
        norm_line = _strip_accents(r["text"] or "").strip().lower()
        if "resuelve" in compact:
            return int(r["page_number"])
        if primero_page is None and (
            norm_line.startswith("primero:") or norm_line.startswith("primero.") or norm_line.startswith("primero ")
        ):
            primero_page = int(r["page_number"])

    if primero_page is not None:
        return primero_page
    if total_pages > 1:
        row = conn.execute(
            """
            SELECT page_number
            FROM pages
            WHERE blob_sha256 = ? AND active_version_id IS NOT NULL AND char_count >= 40
            ORDER BY page_number DESC
            LIMIT 1
            """,
            (blob_sha256,),
        ).fetchone()
        return int(row["page_number"]) if row else None
    return None


def retrieve_overview_evidence_pages(
    question: str,
    case_id: str = "extincion-dominio-01",
    scope: str = "all",
    max_pages: int = 8,
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    """
    Recupera un paquete panorámico y equilibrado de páginas reales (demanda, sentencia inicio + RESUELVE,
    apelación, segunda instancia/Tribunal, última actuación y muestra de otros cuadernos/procesos),
    manteniendo trazabilidad verificable línea por línea.
    """
    where_sql, base_params = _build_location_scope_clause(case_id, scope, alias="l")
    selected_refs: list[tuple[int, int, str]] = []  # (location_id, page_number, blob_sha256)
    seen_blob_pages: set[tuple[str, int]] = set()

    def add_ref(loc_id: int, page_no: int | None, blob_sha: str) -> bool:
        if page_no is None or len(selected_refs) >= max_pages:
            return False
        key = (blob_sha, page_no)
        if key in seen_blob_pages:
            return False
        seen_blob_pages.add(key)
        selected_refs.append((loc_id, page_no, blob_sha))
        return True

    with get_connection(db_path) as conn:
        # Si el usuario pidió una vista panorámica filtrada por un tema/persona/matrícula concreta,
        # reservar hasta 2 espacios para coincidencias FTS5 de esos términos específicos.
        specific_terms = _extract_specific_non_overview_terms(question)
        hybrid_candidates: list[dict[str, Any]] = []
        if specific_terms:
            fts_expr = " OR ".join(f'"{t}"' for t in specific_terms[:8])
            hybrid_candidates = _query_grouped_candidates(
                conn, case_id, fts_expr, specific_terms[:8], scope, ".pdf", 2
            )

        # Determinar casos activos dentro del alcance
        case_rows = conn.execute(
            f"""
            SELECT DISTINCT l.case_id
            FROM file_locations l
            JOIN pages p ON p.blob_sha256 = l.blob_sha256 AND p.active_version_id IS NOT NULL
            WHERE {where_sql} AND lower(l.extension) = '.pdf'
            ORDER BY l.case_id ASC
            """,
            base_params,
        ).fetchall()
        active_case_ids = [r["case_id"] for r in case_rows]

        # 1. Hitos clave por cada proceso activo (en modo ALL reparte cupo entre procesos)
        for cid in active_case_ids:
            if len(selected_refs) >= max_pages - len(hybrid_candidates):
                break
            c_where, c_params = _build_location_scope_clause(cid, scope, alias="l")

            # 1a. Demanda / inicio de Fiscalía
            demanda = conn.execute(
                f"""
                SELECT l.id, l.blob_sha256, COALESCE(b.page_count, 1) AS page_count
                FROM file_locations l
                JOIN file_blobs b ON b.sha256 = l.blob_sha256
                WHERE {c_where} AND lower(l.extension) = '.pdf'
                  AND lower(l.file_name) LIKE '%demanda%'
                  AND lower(l.file_name) NOT LIKE '%contesta%'
                ORDER BY CASE WHEN lower(l.cuaderno_name) LIKE '%fiscalia%' THEN 0 ELSE 1 END,
                         b.page_count DESC
                LIMIT 1
                """,
                c_params,
            ).fetchone()
            if demanda:
                add_ref(demanda["id"], _find_first_readable_page(conn, demanda["blob_sha256"]), demanda["blob_sha256"])

            # 1b. Sentencia de primera instancia (apertura + parte resolutiva)
            sentencia = conn.execute(
                f"""
                SELECT l.id, l.blob_sha256, COALESCE(b.page_count, 1) AS page_count
                FROM file_locations l
                JOIN file_blobs b ON b.sha256 = l.blob_sha256
                WHERE {c_where} AND lower(l.extension) = '.pdf'
                  AND lower(l.file_name) LIKE '%sentencia%'
                  AND lower(l.file_name) NOT LIKE '%notifica%'
                  AND lower(l.file_name) NOT LIKE '%oficio%'
                  AND lower(l.file_name) NOT LIKE '%apelacion%'
                  AND lower(l.file_name) NOT LIKE '%reparto%'
                  AND lower(l.file_name) NOT LIKE '%paso%'
                ORDER BY b.page_count DESC
                LIMIT 1
                """,
                c_params,
            ).fetchone()
            if sentencia:
                first_pg = _find_first_readable_page(conn, sentencia["blob_sha256"])
                add_ref(sentencia["id"], first_pg, sentencia["blob_sha256"])
                res_pg = _find_resolutiva_page(conn, sentencia["blob_sha256"], int(sentencia["page_count"] or 1))
                add_ref(sentencia["id"], res_pg, sentencia["blob_sha256"])

            # 1c. Recurso o concesión de apelación en primera instancia
            apelacion = conn.execute(
                f"""
                SELECT l.id, l.blob_sha256
                FROM file_locations l
                WHERE {c_where} AND lower(l.extension) = '.pdf'
                  AND (lower(l.file_name) LIKE '%recursoapelacion%' OR lower(l.file_name) LIKE '%concedeapelacion%' OR lower(l.file_name) LIKE '%apelacion%')
                  AND lower(l.instance_name) NOT LIKE '%segunda%'
                ORDER BY CASE
                    WHEN lower(l.file_name) LIKE '%recursoapelacion%' THEN 0
                    WHEN lower(l.file_name) LIKE '%concedeapelacion%' THEN 1
                    ELSE 2
                END, l.file_name ASC
                LIMIT 1
                """,
                c_params,
            ).fetchone()
            if apelacion:
                add_ref(apelacion["id"], _find_first_readable_page(conn, apelacion["blob_sha256"]), apelacion["blob_sha256"])

            # 1d. Segunda instancia: Auto que avoca / paso a despacho
            avoca = conn.execute(
                f"""
                SELECT l.id, l.blob_sha256
                FROM file_locations l
                WHERE {c_where} AND lower(l.extension) = '.pdf'
                  AND (lower(l.file_name) LIKE '%avoca%' OR lower(l.file_name) LIKE '%pasodespacho%')
                ORDER BY CASE WHEN lower(l.file_name) LIKE '%avoca%' THEN 0 ELSE 1 END, l.file_name ASC
                LIMIT 1
                """,
                c_params,
            ).fetchone()
            if avoca:
                add_ref(avoca["id"], _find_first_readable_page(conn, avoca["blob_sha256"]), avoca["blob_sha256"])

            # 1e. Última actuación documentada en segunda instancia (priorizando cuaderno de apelación de sentencia)
            latest_segunda = conn.execute(
                f"""
                SELECT l.id, l.blob_sha256
                FROM file_locations l
                JOIN pages p ON p.blob_sha256 = l.blob_sha256 AND p.active_version_id IS NOT NULL
                WHERE {c_where} AND lower(l.extension) = '.pdf'
                  AND (lower(l.instance_name) LIKE '%segunda%' OR lower(l.cuaderno_name) LIKE '%tribunal%')
                ORDER BY CASE WHEN lower(l.cuaderno_name) LIKE '%sentencia%' THEN 0 ELSE 1 END,
                         l.cuaderno_name DESC,
                         l.file_name DESC
                LIMIT 1
                """,
                c_params,
            ).fetchone()
            if latest_segunda:
                add_ref(
                    latest_segunda["id"],
                    _find_first_readable_page(conn, latest_segunda["blob_sha256"]),
                    latest_segunda["blob_sha256"],
                )

            # 1f. Si estamos en alcance global de un solo proceso, incluir cierre de sentencia (si es distinta) y una pieza de oposición/control
            if len(active_case_ids) == 1 and scope == "all":
                if sentencia and int(sentencia["page_count"] or 1) > 3:
                    last_pg = int(sentencia["page_count"])
                    add_ref(sentencia["id"], last_pg, sentencia["blob_sha256"])

                extra_piece = conn.execute(
                    f"""
                    SELECT l.id, l.blob_sha256
                    FROM file_locations l
                    JOIN pages p ON p.blob_sha256 = l.blob_sha256 AND p.active_version_id IS NOT NULL AND p.char_count >= 80
                    WHERE {c_where} AND lower(l.extension) = '.pdf'
                      AND (lower(l.file_name) LIKE '%contesta%' OR lower(l.instance_name) LIKE '%control%')
                    ORDER BY CASE WHEN lower(l.file_name) LIKE '%contesta%' THEN 0 ELSE 1 END, l.file_name ASC
                    LIMIT 1
                    """,
                    c_params,
                ).fetchone()
                if extra_piece:
                    add_ref(
                        extra_piece["id"],
                        _find_first_readable_page(conn, extra_piece["blob_sha256"]),
                        extra_piece["blob_sha256"],
                    )

        # 2. Mezclar coincidencias FTS5 específicas si el usuario mencionó un tema concreto
        for hc in hybrid_candidates:
            add_ref(hc["location_id"], hc["page_number"], hc["blob_sha256"])

        # 3. Relleno genérico (cronología consolidada o PDFs clave de cuadernos distintos) para expedientes sin nombres estándar
        if len(selected_refs) < max_pages:
            tl_rows = conn.execute(
                f"""
                SELECT DISTINCT c.location_id, c.page_number, l.blob_sha256, te.sort_date
                FROM timeline_events te
                JOIN timeline_event_citations tec ON tec.event_id = te.id
                JOIN citations c ON c.id = tec.citation_id
                JOIN file_locations l ON l.id = c.location_id
                WHERE {where_sql}
                ORDER BY te.sort_date ASC, tec.is_original_source DESC
                LIMIT 20
                """,
                base_params,
            ).fetchall()
            if tl_rows:
                sample_indices = [0, len(tl_rows) // 2, len(tl_rows) - 1]
                for idx in dict.fromkeys(sample_indices):
                    r = tl_rows[idx]
                    add_ref(r["location_id"], r["page_number"], r["blob_sha256"])

        if len(selected_refs) < max_pages:
            generic_docs = conn.execute(
                f"""
                SELECT l.id, l.blob_sha256, COALESCE(b.page_count, 1) AS page_count
                FROM file_locations l
                JOIN file_blobs b ON b.sha256 = l.blob_sha256
                JOIN pages p ON p.blob_sha256 = l.blob_sha256 AND p.active_version_id IS NOT NULL
                WHERE {where_sql} AND lower(l.extension) = '.pdf'
                GROUP BY l.id
                ORDER BY b.page_count DESC, l.relative_path ASC
                LIMIT 20
                """,
                base_params,
            ).fetchall()
            for gd in generic_docs:
                if len(selected_refs) >= max_pages:
                    break
                add_ref(gd["id"], _find_first_readable_page(conn, gd["blob_sha256"]), gd["blob_sha256"])

        sources: list[dict[str, Any]] = []
        for idx, (loc_id, page_no, _blob_sha) in enumerate(selected_refs, start=1):
            src = _load_source_for_page(
                conn,
                location_id=loc_id,
                page_number=page_no,
                source_id=f"S{idx}",
            )
            if src is not None:
                sources.append(src)

    return sources


def build_case_overview_context(
    case_id: str = "extincion-dominio-01",
    scope: str = "all",
    db_path: Path = DB_PATH,
) -> str:
    """Construye un mapa estructural compacto del expediente (inventario + cronología en SQLite) para consultas generales."""
    where_sql, base_params = _build_location_scope_clause(case_id, scope, alias="l")
    with get_connection(db_path) as conn:
        cases = conn.execute(
            "SELECT id, name, radicado FROM cases"
            + ("" if not case_id or case_id.upper() == "ALL" else " WHERE id = ?"),
            () if not case_id or case_id.upper() == "ALL" else (case_id,),
        ).fetchall()

        totals = conn.execute(
            f"""
            SELECT
                COUNT(*) AS total_files,
                SUM(CASE WHEN lower(l.extension) = '.pdf' THEN 1 ELSE 0 END) AS pdf_files,
                SUM(CASE WHEN lower(l.extension) = '.srt' THEN 1 ELSE 0 END) AS srt_files,
                SUM(CASE WHEN lower(l.extension) = '.xlsm' THEN 1 ELSE 0 END) AS xlsm_files
            FROM file_locations l
            WHERE {where_sql}
            """,
            base_params,
        ).fetchone()

        page_totals = conn.execute(
            f"""
            SELECT
                COUNT(DISTINCT p.id) AS total_pages,
                SUM(CASE WHEN p.status IN ('extracted_text', 'ocr_done') THEN 1 ELSE 0 END) AS readable_pages,
                SUM(CASE WHEN p.status = 'pending_ocr' THEN 1 ELSE 0 END) AS pending_ocr_pages,
                SUM(CASE WHEN p.status = 'illegible' THEN 1 ELSE 0 END) AS illegible_pages
            FROM pages p
            JOIN (
                SELECT DISTINCT l.blob_sha256
                FROM file_locations l
                WHERE {where_sql} AND lower(l.extension) = '.pdf'
            ) uniq ON uniq.blob_sha256 = p.blob_sha256
            """,
            base_params,
        ).fetchone()

        cuadernos = conn.execute(
            f"""
            SELECT
                c.name AS case_name,
                l.instance_name,
                l.cuaderno_name,
                COUNT(*) AS files_cnt,
                COALESCE(SUM(CASE WHEN lower(l.extension) = '.pdf' THEN COALESCE(b.page_count, 0) ELSE 0 END), 0) AS pdf_pages
            FROM file_locations l
            JOIN cases c ON c.id = l.case_id
            LEFT JOIN file_blobs b ON b.sha256 = l.blob_sha256
            WHERE {where_sql}
            GROUP BY c.name, l.instance_name, l.cuaderno_name
            ORDER BY c.name, l.instance_name, l.cuaderno_name
            """,
            base_params,
        ).fetchall()

        tl_sql = """
            SELECT
                te.sort_date,
                te.date_label,
                te.stage,
                te.actor,
                te.action_type,
                te.has_original_source,
                te.title,
                te.summary,
                EXISTS (
                    SELECT 1 FROM document_extractions de
                    WHERE de.case_id = te.case_id
                      AND de.event_key = te.event_key
                      AND de.extractor_mode = 'ai'
                ) AS has_ai
            FROM timeline_events te
        """
        tl_params: list[Any] = []
        if case_id and case_id.upper() != "ALL":
            tl_sql += " WHERE te.case_id = ?"
            tl_params.append(case_id)
        tl_sql += " ORDER BY te.sort_date ASC, te.stage ASC"
        tl_events = conn.execute(tl_sql, tl_params).fetchall()

    lines: list[str] = [
        "=== MAPA ESTRUCTURAL DEL EXPEDIENTE (contexto de inventario en SQLite; NO usar como source_id de citas) ==="
    ]
    for c in cases:
        rad = f" · Radicado: {c['radicado']}" if c["radicado"] else ""
        lines.append(f"- Proceso: {c['name']}{rad}")

    if totals:
        lines.append(
            f"- Inventario en alcance ({scope}): {totals['total_files']} archivos "
            f"({totals['pdf_files'] or 0} PDFs, {totals['srt_files'] or 0} audiencias con subtítulos .srt, "
            f"{totals['xlsm_files'] or 0} índices .xlsm)."
        )
    if page_totals and page_totals["total_pages"]:
        lines.append(
            f"- Páginas PDF indexadas: {page_totals['readable_pages'] or 0}/{page_totals['total_pages']} legibles "
            f"(pendientes OCR: {page_totals['pending_ocr_pages'] or 0}, ilegibles: {page_totals['illegible_pages'] or 0})."
        )

    if cuadernos:
        lines.append("- Cuadernos y volumen documental:")
        for q in cuadernos[:16]:
            prefix = f"[{q['case_name']}] " if len(cases) > 1 else ""
            lines.append(
                f"  · {prefix}{q['instance_name']} / {q['cuaderno_name']}: {q['files_cnt']} archivos ({q['pdf_pages']} págs PDF)"
            )

    if tl_events:
        ai_events = [ev for ev in tl_events if ev["has_ai"]]
        if ai_events:
            # Filtrar a hitos procesales sustantivos si hay muchos, conservando siempre inicio, centro y cierre (últimas actuaciones)
            substantive = [
                ev for ev in ai_events
                if ev["action_type"] in ("decision", "peticion", "recurso") or ev["has_original_source"]
            ]
            pool = substantive if len(substantive) >= 10 else ai_events
            dated_pool = [ev for ev in pool if (ev["sort_date"] or "9999") < "9999" and (ev["sort_date"] or "") >= "2010"]
            if len(dated_pool) >= 8:
                pool = dated_pool

            max_show = 20
            if len(pool) <= max_show:
                sampled = pool
            else:
                head = pool[:6]
                tail = pool[-8:]
                mid_pool = pool[6:-8]
                step = max(1, len(mid_pool) // 6)
                mid = mid_pool[::step][:6]
                sampled = head + mid + tail

            lines.append(
                f"- Cronología IA consolidada ({len(ai_events)} actuaciones verificadas en SQLite; muestra inicio→desarrollo→cierre; para citas [1] usa únicamente S1..Sn):"
            )
            for ev in sampled:
                brief = (ev["summary"] or "").strip().replace("\n", " ")
                if len(brief) > 130:
                    brief = brief[:127] + "..."
                lines.append(
                    f"  · {ev['date_label']} | {ev['actor']} | {ev['title']} — {brief}"
                )
        else:
            lines.append(
                "- Índice panorámico de actuaciones registradas (para fechas exactas prioriza SIEMPRE el texto literal de las fuentes S1..Sn):"
            )
            for ev in tl_events[:8]:
                lines.append(f"  · {ev['stage']} | {ev['title']}")

    return "\n".join(lines)


def retrieve_evidence_pages(
    question: str,
    case_id: str = "extincion-dominio-01",
    scope: str = "all",
    max_pages: int = 10,
    max_lines_per_srt_window: int = 36,
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    """Recupera páginas completas (priorizando PDFs escritos y complementando con ventanas .srt)."""
    terms = extract_search_terms(question)
    if not terms:
        return []

    fts_or_expr = " OR ".join(f'"{t}"' for t in terms)
    asks_audio = bool(set(terms) & {"video", "declaracion", "audiencia", "testigo", "declarante"})
    srt_quota = min(4, max_pages // 2) if asks_audio else min(2, max_pages // 4)
    pdf_quota = max_pages - srt_quota

    with get_connection(db_path) as conn:
        pdf_candidates = _query_grouped_candidates(
            conn, case_id, fts_or_expr, terms, scope, ".pdf", pdf_quota
        )
        srt_candidates = _query_grouped_candidates(
            conn, case_id, fts_or_expr, terms, scope, ".srt", max_pages - len(pdf_candidates)
        )
        candidate_pages = pdf_candidates + srt_candidates[: max_pages - len(pdf_candidates)]

        sources: list[dict[str, Any]] = []
        for idx, row in enumerate(candidate_pages, start=1):
            src = _load_source_for_page(
                conn,
                location_id=row["location_id"],
                page_number=row["page_number"],
                source_id=f"S{idx}",
                hit_count=row["hit_count"],
                center_line=row.get("best_hit_line") or row["first_hit_line"] or 1,
                max_lines_per_srt_window=max_lines_per_srt_window,
            )
            if src is not None:
                sources.append(src)

    return sources


def format_sources_for_prompt(sources: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    for src in sources:
        rad_part = f" | Radicado: {src['caseRadicado']}" if src.get("caseRadicado") else ""
        header = (
            f"=== FUENTE {src['sourceId']} ===\n"
            f"Proceso: {src.get('caseName', 'Expediente')}{rad_part}\n"
            f"Archivo: {src['relativePath']}\n"
            f"Tipo: {'Video/SRT (transcripción automática)' if src['fileType'] == 'video' else 'PDF'}\n"
            f"Página: {src['page']} de {src['totalPages']} | Versión: {src['versionLabel']}"
            + (f" | {src['folio']}" if src["folio"] else "")
        )
        body_lines = []
        for ln in src["lines"]:
            ts = f" [{ln['timestampStart']}]" if ln["timestampStart"] else ""
            body_lines.append(f"[L{ln['number']}]{ts} {ln['text']}")
        blocks.append(header + "\n" + "\n".join(body_lines))
    return "\n\n".join(blocks)
