"""Script CLI para ejecutar el Hito 1 (Inventario local) directamente desde terminal."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.services.inventory import scan_expediente


def main() -> None:
    report = scan_expediente()
    s = report["summary"]
    print("=== INVENTARIO LOCAL COMPLETADO ===")
    print(f"Carpeta raíz:      {s['rootPath']}")
    print(f"Archivos totales:  {s['totalLocations']} (únicos: {s['uniqueFiles']}, duplicados: {s['duplicateLocations']}, carpetas vacías: {s['emptyDirs']})")
    print(f"Tamaño total:      {s['totalSizeMB']} MB")
    print(f"PDFs:              {s['pdfs']} (válidos: {s['pdfValid']}, inválidos: {s['pdfInvalid']})")
    print(f"  - Páginas total: {s['totalPages']}")
    print(f"  - Texto nativo:  {s['textPages']} págs ({s['pdfsNativeText']} PDFs 100% texto)")
    print(f"  - Requieren OCR: {s['scannedPages']} págs ({s['pdfsNeedsOcr']} solo escaneados, {s['pdfsMixedOcr']} mixtos)")
    print(f"  - PDFs >150 MB:  {s['largePdfsOver150MB']}")
    print(f"Videos .mp4:       {s['videos']} (con .srt emparejado: {s['videosWithSrt']})")
    print(f"Subtítulos .srt:   {s['subtitles']}")
    print(f"Índices .xlsm:     {s['indicesXlsm']} ({s['xlsmTotalEntries']} filas extraídas sin macros)")
    print(f"Accesos .url:      {s['urlShortcuts']}")

    print("\n=== DESGLOSE POR CUADERNO ===")
    for f in report["folders"]:
        print(
            f"  {f['instanceName']}/{f['cuadernoName']:48s} | {f['fileCount']:3d} arch | "
            f"{f['pdfCount']:3d} pdf | {f['totalPages']:5d} págs ({f['scannedPages']:5d} OCR) | {f['sizeMB']:7.2f} MB"
        )

    if report["duplicates"]:
        print(f"\n=== DUPLICADOS DETECTADOS ({len(report['duplicates'])} grupos) ===")
        for d in report["duplicates"]:
            print(f"  [{d['count']}x · {d['sizeMB']} MB · {d['sha256'][:12]}]")
            for p in d["paths"]:
                print(f"    - {p}")


if __name__ == "__main__":
    main()
