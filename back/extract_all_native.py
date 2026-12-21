"""Script CLI para extraer el texto nativo de TODOS los PDFs y .srt del expediente (Hito 5)."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.db.database import get_connection
from app.services.extractor import extract_location
from app.services.jobs import get_coverage_stats


def main() -> None:
    t0 = time.perf_counter()
    with get_connection() as conn:
        targets = conn.execute(
            """
            SELECT MIN(id) AS id, MIN(relative_path) AS relative_path
            FROM file_locations
            WHERE case_id = 'extincion-dominio-01'
              AND missing_on_disk = 0
              AND is_empty_dir = 0
              AND extension IN ('.pdf', '.srt')
            GROUP BY blob_sha256
            ORDER BY relative_path ASC
            """
        ).fetchall()

    print(f"Extrayendo texto nativo de {len(targets)} documentos únicos...", flush=True)
    total_ext = 0
    total_ocr_pending = 0
    total_lines = 0
    for idx, t in enumerate(targets, start=1):
        res = extract_location(t["id"], force=False)
        total_ext += res["extractedPages"]
        total_ocr_pending += res["pendingOcrPages"]
        total_lines += res["totalLines"]
        if idx % 20 == 0 or idx == len(targets):
            print(
                f"  [{idx}/{len(targets)}] +{total_ext} págs texto | +{total_ocr_pending} págs OCR | +{total_lines} líneas",
                flush=True,
            )

    cov = get_coverage_stats()
    elapsed = time.perf_counter() - t0
    print(f"\n=== EXTRACCIÓN COMPLETA HITO 5 EN {elapsed:.1f}s ===")
    print(cov)


if __name__ == "__main__":
    main()
