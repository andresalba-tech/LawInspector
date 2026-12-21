"""Script CLI para ejecutar la extracción piloto del Hito 2 (121Sentencia.pdf + C08 + 12 .srt)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.services.extractor import extract_pilot_documents
from app.services.search import search_literal


def main() -> None:
    res = extract_pilot_documents()
    print("=== EXTRACCIÓN PILOTO HITO 2 COMPLETADA ===")
    print(f"Documentos procesados: {res['documentsProcessed']}")
    print(f"Páginas extraídas:     {res['extractedPages']}")
    print(f"Páginas pendientes OCR:{res['pendingOcrPages']}")
    print(f"Líneas indexadas FTS5: {res['totalLines']}")

    for term in ["RESUELVE", "medidas cautelares", "matricula"]:
        found = search_literal(term, limit=3)
        print(f"\nBúsqueda literal '{term}': {found['totalMatches']} coincidencias (top 3):")
        for m in found["matches"]:
            print(
                f"  - {m['relativePath']} · p.{m['page']} · L{m['lineNumber']} ({m['transcriptionVersion']}): "
                f"{m['matchedLine'][:100]}"
            )


if __name__ == "__main__":
    main()
