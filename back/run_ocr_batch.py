"""Script CLI para correr lotes de OCR local (RapidOCR) con checkpoint por página."""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.services.jobs import get_coverage_stats
from app.services.ocr import run_ocr_batch


def main() -> None:
    parser = argparse.ArgumentParser(description="Corre OCR local (RapidOCR) sobre páginas pending_ocr.")
    parser.add_argument("--cuaderno", default=None, help="Filtrar por cuaderno (ej. C08TribunalApelacionSentencia).")
    parser.add_argument("--max-pages", type=int, default=25, help="Máximo de páginas en este lote.")
    parser.add_argument("--dpi", type=int, default=180, help="Resolución de renderizado para OCR.")
    args = parser.parse_args()

    t0 = time.perf_counter()

    def _on_progress(done: int, total: int, label: str) -> None:
        if done == 1 or done % 10 == 0 or done == total:
            elapsed = time.perf_counter() - t0
            rate = elapsed / max(done, 1)
            eta_min = (total - done) * rate / 60.0
            print(
                f"  [{done}/{total}] ({rate:.2f}s/pág · ETA ~{eta_min:.1f} min) {label}",
                flush=True,
            )

    res = run_ocr_batch(
        cuaderno=args.cuaderno,
        max_pages=args.max_pages,
        dpi=args.dpi,
        on_progress=_on_progress,
    )
    elapsed = time.perf_counter() - t0
    print(f"\n=== LOTE OCR COMPLETADO EN {elapsed/60.0:.1f} min ({elapsed:.1f}s) ===", flush=True)
    print(res, flush=True)
    print("COBERTURA ACTUAL:", get_coverage_stats(), flush=True)


if __name__ == "__main__":
    main()
