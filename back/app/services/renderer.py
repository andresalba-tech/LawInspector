from __future__ import annotations

from pathlib import Path

import pymupdf

from app.config import DATA_DIR, DB_PATH, resolve_case_file_path
from app.db.database import get_connection

PAGE_CACHE_DIR = DATA_DIR / "page_cache"


def render_single_page_pdf(
    location_id: int,
    page_number: int,
    db_path: Path = DB_PATH,
) -> tuple[bytes, str]:
    """Extrae y devuelve únicamente la página solicitada como un PDF liviano de 1 página."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT l.relative_path, l.file_name, l.extension, l.blob_sha256, c.root_path
            FROM file_locations l
            JOIN cases c ON c.id = l.case_id
            WHERE l.id = ?
            """,
            (location_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"Documento no encontrado: {location_id}")
        if row["extension"].lower() != ".pdf":
            raise ValueError("El visor de página PDF solo aplica a archivos .pdf.")

        pdf_path = resolve_case_file_path(row["root_path"], row["relative_path"])
        if not pdf_path.exists():
            raise FileNotFoundError(
                f"PDF no encontrado en disco ({pdf_path}). Copia la carpeta del expediente en "
                "tu carpeta local LawInspector\\Expedientes o actualiza su ubicación en Configuración."
            )
        blob_sha = row["blob_sha256"] or f"loc-{location_id}"
        file_name = row["file_name"]

    PAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = PAGE_CACHE_DIR / f"{blob_sha[:24]}_p{page_number}.pdf"
    if cache_file.exists():
        return cache_file.read_bytes(), f"{Path(file_name).stem}_p{page_number}.pdf"

    with pymupdf.open(pdf_path) as src:
        if page_number < 1 or page_number > len(src):
            raise IndexError(f"Página {page_number} fuera de rango (1..{len(src)}).")
        single = pymupdf.open()
        try:
            single.insert_pdf(src, from_page=page_number - 1, to_page=page_number - 1)
            pdf_bytes = single.tobytes(garbage=3, deflate=True)
        finally:
            single.close()

    cache_file.write_bytes(pdf_bytes)
    return pdf_bytes, f"{Path(file_name).stem}_p{page_number}.pdf"
