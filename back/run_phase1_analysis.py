"""Script CLI reanudable para ejecutar el Analista IA de la Fase 1 (piezas clave) y actualizar la cronología."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.services.agents.analyst import list_phase1_key_locations, run_ai_analysis_batch
from app.services.agents.chronicler import get_timeline_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Ejecuta el Analista IA de Fase 1 o Fase 2 (reanudable).")
    parser.add_argument("--case-id", default="extincion-dominio-01")
    parser.add_argument("--preset", choices=["phase1", "all"], default="phase1")
    parser.add_argument("--cuaderno", default=None, help="Opcional: restringir a un cuaderno específico")
    parser.add_argument("--section-size", type=int, default=8)
    parser.add_argument("--strategy", choices=["smart", "full"], default="smart")
    parser.add_argument("--provider", default="auto", help="auto | gemini | ollama | ...")
    parser.add_argument("--pace", type=float, default=2.5, help="Pausa entre secciones Gemini para evitar 429 RPM")
    parser.add_argument("--max-docs", type=int, default=None, help="Limitar número de documentos en esta corrida")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    targets = list_phase1_key_locations(case_id=args.case_id, cuaderno=args.cuaderno, preset=args.preset)
    pending = targets if args.force else [t for t in targets if not t["alreadyCompleted"]]
    tag = "Fase 2" if (args.preset == "all" or args.cuaderno) else "Fase 1"
    print(
        f"[{tag}] Expediente: {args.case_id} | Preset: {args.preset} | Cuaderno: {args.cuaderno or 'todos'} "
        f"| Piezas objetivo: {len(targets)} | Pendientes: {len(pending)} | Estrategia: {args.strategy} | Motor: {args.provider}",
        flush=True,
    )

    t0 = time.perf_counter()

    def _progress(done: int, total: int, label: str) -> None:
        print(f"[{tag}] {label} (completados: {done}/{total})", flush=True)

    res = run_ai_analysis_batch(
        case_id=args.case_id,
        preset=args.preset,
        cuaderno=args.cuaderno,
        section_size=args.section_size,
        page_strategy=args.strategy,
        preferred_provider=args.provider,
        pace_seconds=args.pace,
        force=args.force,
        max_documents=args.max_docs,
        on_progress=_progress,
    )

    elapsed = time.perf_counter() - t0
    tl = get_timeline_payload(case_id=args.case_id)
    cov = tl["coverage"]
    print(f"\n=== RESUMEN {tag.upper()} ===", flush=True)
    print(
        f"Tiempo: {elapsed:.1f}s | Completados ahora: {res['completedNow']}/{res['queuedNow']} "
        f"| Actuaciones IA nuevas: {res['extractionsSavedNow']} | Errores: {len(res['errors'])}",
        flush=True,
    )
    print(
        f"Cronología consolidada: {cov['totalTimelineEvents']} actuaciones | "
        f"Docs IA completados: {cov['aiCompletedDocs']} | Discrepancias: {cov['discrepanciesCount']}",
        flush=True,
    )
    if res["errors"]:
        print("Errores registrados:", flush=True)
        for e in res["errors"]:
            print(f"  - {e['relativePath']}: {e['error']}", flush=True)


if __name__ == "__main__":
    main()
