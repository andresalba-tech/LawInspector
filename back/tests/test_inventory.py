from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

from app.services.inventory import get_inventory_report, scan_expediente


class InventoryServiceTests(unittest.TestCase):
    def test_scan_is_idempotent_detects_duplicates_and_pairs_srt(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "ExpedientePrueba"
            folder_a = source / "01PrimeraInstancia" / "C02Juzgado"
            folder_b = source / "02SegundaInstancia" / "C08TribunalApelacionSentencia"
            empty_dir = source / "03ControlesLegalidad" / "CarpetaVacia"
            folder_a.mkdir(parents=True)
            folder_b.mkdir(parents=True)
            empty_dir.mkdir(parents=True)

            # PDF con texto nativo (duplicado en dos cuadernos)
            pdf_doc = pymupdf.open()
            page = pdf_doc.new_page()
            page.insert_text(
                (72, 72),
                "Sentencia de primera instancia en proceso de extincion de dominio sobre el inmueble.",
            )
            pdf_bytes = pdf_doc.tobytes()
            pdf_doc.close()

            (folder_a / "Sentencia.pdf").write_bytes(pdf_bytes)
            (folder_b / "SentenciaCopia.pdf").write_bytes(pdf_bytes)

            # Video + subtítulo emparejado
            (folder_a / "025Audiencia.mp4").write_bytes(b"fake-mp4-content")
            (folder_a / "025Audiencia.srt").write_text(
                "1\n00:00:01,000 --> 00:00:04,000\nBuenos dias senor juez.\n",
                encoding="utf-8",
            )

            # Acceso directo .url
            (folder_a / "001Plano.url").write_text(
                "[InternetShortcut]\nURL=https://example.org/plano.pdf\n",
                encoding="utf-8",
            )

            db_path = tmp_path / "test.sqlite3"
            report_1 = scan_expediente(
                case_id="test-case",
                case_name="Prueba",
                source_dir=source,
                db_path=db_path,
            )
            s1 = report_1["summary"]

            self.assertEqual(s1["totalLocations"], 5)
            self.assertEqual(s1["uniqueFiles"], 4)
            self.assertEqual(s1["duplicateLocations"], 1)
            self.assertEqual(s1["emptyDirs"], 1)
            self.assertEqual(s1["pdfs"], 2)
            self.assertEqual(s1["totalPages"], 2)
            self.assertEqual(s1["textPages"], 2)
            self.assertEqual(s1["scannedPages"], 0)
            self.assertEqual(s1["videos"], 1)
            self.assertEqual(s1["videosWithSrt"], 1)
            self.assertEqual(s1["urlShortcuts"], 1)
            self.assertEqual(len(report_1["duplicates"]), 1)

            # Re-escaneo idempotente: no debe duplicar registros
            report_2 = scan_expediente(
                case_id="test-case",
                case_name="Prueba",
                source_dir=source,
                db_path=db_path,
            )
            self.assertEqual(report_2["summary"]["totalLocations"], 5)
            self.assertEqual(len(report_2["items"]), 6)  # 5 archivos + 1 carpeta vacía

            # Lectura posterior desde SQLite
            read_back = get_inventory_report(case_id="test-case", db_path=db_path)
            self.assertEqual(read_back["summary"]["uniqueFiles"], 4)


if __name__ == "__main__":
    unittest.main()
