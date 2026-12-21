from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf
from PIL import Image, ImageDraw

from app.services.extractor import extract_location
from app.services.inventory import scan_expediente
from app.services.jobs import get_coverage_stats
from app.services.ocr import is_ocr_available, ocr_single_page
from app.services.search import search_literal


class OcrAndJobsHito5Tests(unittest.TestCase):
    def test_scanned_pdf_ocr_creates_v2_and_indexes_in_fts5(self):
        self.assertTrue(is_ocr_available(), "rapidocr-onnxruntime debe estar disponible")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "ExpOcr"
            folder = source / "01PrimeraInstancia" / "C02Juzgado"
            folder.mkdir(parents=True)

            # Crear imagen con texto claro y meterla como PDF solo imagen (escaneado)
            img = Image.new("RGB", (1200, 400), color="white")
            draw = ImageDraw.Draw(img)
            # Usar fuente escalada de PyMuPDF para garantizar texto nítido para OCR
            src_pdf = pymupdf.open()
            sp = src_pdf.new_page(width=595, height=300)
            sp.insert_text((40, 80), "JUZGADO ESPECIALIZADO EXTINCION DE DOMINIO", fontsize=18)
            sp.insert_text((40, 130), "MATRICULA INMOBILIARIA 50C-778899", fontsize=18)
            pix = sp.get_pixmap(dpi=200)
            png_bytes = pix.tobytes("png")
            src_pdf.close()

            scanned_pdf = pymupdf.open()
            page = scanned_pdf.new_page(width=595, height=300)
            page.insert_image(page.rect, stream=png_bytes)
            scanned_pdf.save(folder / "EscaneadoPrueba.pdf")
            scanned_pdf.close()

            db_path = tmp_path / "hito5.sqlite3"
            inv = scan_expediente(case_id="c5", case_name="OCR Test", source_dir=source, db_path=db_path)
            loc_id = int(inv["items"][0]["id"].replace("loc-", ""))

            # 1. Extracción nativa debe marcar pending_ocr
            ext = extract_location(loc_id, db_path=db_path)
            self.assertEqual(ext["pendingOcrPages"], 1)
            self.assertEqual(ext["extractedPages"], 0)

            cov_before = get_coverage_stats(case_id="c5", db_path=db_path)
            self.assertEqual(cov_before["pendingOcrPages"], 1)
            self.assertEqual(cov_before["ocrDonePages"], 0)

            # 2. Correr RapidOCR real sobre la página escaneada → crea v2 y llena FTS5
            ocr_res = ocr_single_page(loc_id, 1, dpi=180, db_path=db_path)
            self.assertEqual(ocr_res["status"], "ocr_done")
            self.assertEqual(ocr_res["versionLabel"], "v2")
            self.assertGreaterEqual(ocr_res["lineCount"], 1)

            cov_after = get_coverage_stats(case_id="c5", db_path=db_path)
            self.assertEqual(cov_after["pendingOcrPages"], 0)
            self.assertEqual(cov_after["ocrDonePages"], 1)

            # 3. Buscar en FTS5 el texto reconocido por OCR
            found = search_literal("778899", case_id="c5", db_path=db_path)
            self.assertGreaterEqual(found["totalMatches"], 1)
            self.assertEqual(found["matches"][0]["transcriptionVersion"], "v2")


if __name__ == "__main__":
    unittest.main()
