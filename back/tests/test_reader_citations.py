from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

from app.services.citations import create_citation, get_page_transcription, resolve_citation
from app.services.extractor import create_transcription_revision, extract_location
from app.services.inventory import scan_expediente
from app.services.renderer import render_single_page_pdf
from app.services.search import search_literal


class ReaderAndCitationsTests(unittest.TestCase):
    def test_extract_search_citation_and_v2_preserves_v1_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "ExpTest"
            folder = source / "01PrimeraInstancia" / "C02Juzgado"
            folder.mkdir(parents=True)

            # Crear PDF de 2 páginas con texto conocido
            doc = pymupdf.open()
            p1 = doc.new_page()
            p1.insert_text((72, 72), "JUZGADO ESPECIALIZADO DE EXTINCION DE DOMINIO")
            p1.insert_text((72, 92), "Folio 214")
            p1.insert_text((72, 112), "La defensa solicita el levantamiento de la medida cautelar.")

            p2 = doc.new_page()
            p2.insert_text((72, 72), "RESUELVE:")
            p2.insert_text((72, 92), "PRIMERO: Declarar la extinción de dominio sobre la matrícula 50C-12345.")
            pdf_path = folder / "SentenciaTest.pdf"
            doc.save(pdf_path)
            doc.close()

            db_path = tmp_path / "test_hito2.sqlite3"
            inv = scan_expediente(case_id="c1", case_name="Test", source_dir=source, db_path=db_path)
            loc_id = int(inv["items"][0]["id"].replace("loc-", ""))

            # 1. Extraer páginas con líneas numeradas desde 1
            ext_res = extract_location(loc_id, db_path=db_path)
            self.assertEqual(ext_res["totalPages"], 2)
            self.assertEqual(ext_res["extractedPages"], 2)
            self.assertEqual(ext_res["pendingOcrPages"], 0)

            # 2. Búsqueda literal sin tildes (FTS5 unicode61 remove_diacritics 2)
            search_res = search_literal("extincion matricula", case_id="c1", db_path=db_path)
            self.assertEqual(search_res["totalMatches"], 1)
            hit = search_res["matches"][0]
            self.assertEqual(hit["page"], 2)
            self.assertEqual(hit["transcriptionVersion"], "v1")

            # 3. Crear cita persistente sobre v1 y verificar deterministamente
            cit_v1 = create_citation(
                location_id=loc_id,
                page_number=2,
                line_start=hit["lineNumber"],
                line_end=hit["lineNumber"],
                quoted_text="Declarar la extinción de dominio sobre la matrícula 50C-12345",
                db_path=db_path,
            )
            self.assertTrue(cit_v1["verified"])
            self.assertEqual(cit_v1["transcriptionVersion"], "v1")

            # Una cita con texto alterado NO pasa la verificación determinista
            cit_bad = create_citation(
                location_id=loc_id,
                page_number=2,
                line_start=hit["lineNumber"],
                line_end=hit["lineNumber"],
                quoted_text="El juzgado concedió la devolución inmediata del bien",
                db_path=db_path,
            )
            self.assertFalse(cit_bad["verified"])

            # 4. Crear corrección v2 en la página 2: la cita emitida sobre v1 DEBE seguir funcionando
            rev = create_transcription_revision(
                location_id=loc_id,
                page_number=2,
                lines_text=[
                    "RESUELVE:",
                    "PRIMERO: Declarar la extinción de dominio sobre la matrícula 50C-99999 corregida.",
                ],
                engine="manual_correction",
                note="Corrección de OCR en número de matrícula",
                db_path=db_path,
            )
            self.assertEqual(rev["versionLabel"], "v2")

            # La búsqueda ahora encuentra v2 (50C-99999)
            search_v2 = search_literal("50C-99999", case_id="c1", db_path=db_path)
            self.assertEqual(search_v2["totalMatches"], 1)
            self.assertEqual(search_v2["matches"][0]["transcriptionVersion"], "v2")

            # La cita previa sobre v1 sigue resolviendo y validando intacta
            resolved_v1 = resolve_citation(cit_v1["id"], db_path=db_path)
            self.assertEqual(resolved_v1["transcriptionVersion"], "v1")
            self.assertFalse(resolved_v1["isActiveVersion"])
            self.assertTrue(resolved_v1["verified"])
            self.assertIn("50C-12345", resolved_v1["quote"])

            # La página expone ambas versiones (v2 activa y v1 histórica)
            page_view = get_page_transcription(loc_id, 2, db_path=db_path)
            self.assertEqual(page_view["activeVersion"], "v2")
            self.assertEqual(len(page_view["versions"]), 2)

            # 5. Renderizado de 1 sola página PDF
            page_bytes, fname = render_single_page_pdf(loc_id, 2, db_path=db_path)
            self.assertTrue(page_bytes.startswith(b"%PDF-"))
            self.assertTrue(fname.endswith("_p2.pdf"))
            with pymupdf.open(stream=page_bytes, filetype="pdf") as single_doc:
                self.assertEqual(len(single_doc), 1)


if __name__ == "__main__":
    unittest.main()
