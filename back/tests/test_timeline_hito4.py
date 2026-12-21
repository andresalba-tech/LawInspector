from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

from app.services.agents.analyst import (
    ExtractedActuacion,
    SectionAnalysisOutput,
    analyze_document_with_ai,
    run_ai_analysis_batch,
    seed_pilot_extractions_deterministic,
)
from app.services.agents.chronicler import (
    HISTORY_MD_PATH,
    get_history_markdown_path,
    rebuild_timeline_and_markdown,
)
from app.services.agents.retriever import build_case_overview_context
from app.services.extractor import extract_location
from app.services.inventory import scan_expediente


class ScriptedAnalystLLM:
    last_used_provider = "fake"
    last_used_model = "fake-analyst"

    def __init__(self, responses: list[SectionAnalysisOutput]):
        self.responses = list(responses)
        self.calls = 0

    def generate_structured(self, **_kwargs):
        out = self.responses[self.calls]
        self.calls += 1
        return out


class TimelineHito4Tests(unittest.TestCase):
    def test_out_of_order_merge_discrepancy_resume_and_duplicate_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "ExpHito4"
            folder_juz = source / "01PrimeraInstancia" / "C02Juzgado"
            folder_dup = source / "02SegundaInstancia" / "C08TribunalApelacionSentencia"
            folder_juz.mkdir(parents=True)
            folder_dup.mkdir(parents=True)

            # 1) Sentencia de 2 páginas (se procesará con section_size=1 para probar interrupción/reanudación)
            sent_doc = pymupdf.open()
            p1 = sent_doc.new_page()
            p1.insert_text((72, 72), "ANTECEDENTES: El 15 de marzo de 2022 la defensa solicitó levantar las medidas.")
            p2 = sent_doc.new_page()
            p2.insert_text((72, 72), "SENTENCIA del 10 de mayo de 2024: RESUELVE negar la pretensión extintiva.")
            sent_bytes = sent_doc.tobytes()
            sent_doc.close()

            (folder_juz / "121Sentencia.pdf").write_bytes(sent_bytes)
            # Duplicado exacto en otra carpeta (mismo sha256)
            (folder_dup / "121SentenciaCopia.pdf").write_bytes(sent_bytes)

            # 2) Escrito original de la petición (leído DESPUÉS de la sentencia y con fecha levemente distinta)
            pet_doc = pymupdf.open()
            pp1 = pet_doc.new_page()
            pp1.insert_text((72, 72), "MEMORIAL RADICADO EL 18 DE MARZO DE 2022: La defensa solicita levantar las medidas.")
            pet_doc.save(folder_juz / "010PeticionDefensa.pdf")
            pet_doc.close()

            db_path = tmp_path / "hito4.sqlite3"
            md_path = tmp_path / "historia_del_expediente.md"
            inv = scan_expediente(case_id="c4", case_name="Prueba Hito 4", source_dir=source, db_path=db_path)

            loc_by_name = {item["name"]: int(item["id"].replace("loc-", "")) for item in inv["items"]}
            sent_loc = loc_by_name["121Sentencia.pdf"]
            dup_loc = loc_by_name["121SentenciaCopia.pdf"]
            pet_loc = loc_by_name["010PeticionDefensa.pdf"]

            extract_location(sent_loc, db_path=db_path)
            extract_location(pet_loc, db_path=db_path)

            llm = ScriptedAnalystLLM(
                [
                    # Sección 1 de la sentencia (mención en antecedentes)
                    SectionAnalysisOutput(
                        actuaciones=[
                            ExtractedActuacion(
                                event_key="peticion_levantamiento_medidas_defensa",
                                event_date="2022-03-15",
                                date_label="15 de marzo de 2022",
                                date_certainty="confirmada",
                                document_date="2024-05-10",
                                actor="Defensa",
                                action_type="peticion",
                                title="Solicitud de levantamiento de medidas cautelares",
                                summary="Mencionada en los antecedentes de la sentencia.",
                                is_original_source=False,
                                page=1,
                                line_start=1,
                                line_end=1,
                                quoted_text="El 15 de marzo de 2022 la defensa solicitó levantar las medidas.",
                            )
                        ]
                    ),
                    # Sección 2 de la sentencia (decisión original)
                    SectionAnalysisOutput(
                        actuaciones=[
                            ExtractedActuacion(
                                event_key="sentencia_primera_instancia",
                                event_date="2024-05-10",
                                date_label="10 de mayo de 2024",
                                date_certainty="confirmada",
                                document_date="2024-05-10",
                                actor="Juzgado",
                                action_type="decision",
                                title="Sentencia de primera instancia",
                                summary="El juzgado resuelve negar la pretensión extintiva.",
                                is_original_source=True,
                                page=2,
                                line_start=1,
                                line_end=1,
                                quoted_text="RESUELVE negar la pretensión extintiva.",
                            )
                        ]
                    ),
                    # Escrito original leído DESPUÉS, con discrepancia de fecha (2022-03-18 vs 2022-03-15)
                    SectionAnalysisOutput(
                        actuaciones=[
                            ExtractedActuacion(
                                event_key="peticion_levantamiento_medidas_defensa",
                                event_date="2022-03-18",
                                date_label="18 de marzo de 2022",
                                date_certainty="confirmada",
                                document_date="2022-03-18",
                                actor="Defensa",
                                action_type="peticion",
                                title="Solicitud original de levantamiento de medidas cautelares",
                                summary="Memorial original radicado por la defensa solicitando levantar las medidas.",
                                is_original_source=True,
                                page=1,
                                line_start=1,
                                line_end=1,
                                quoted_text="La defensa solicita levantar las medidas.",
                            )
                        ]
                    ),
                ]
            )

            # A. Interrupción tras sección 1 de la sentencia
            res_part1 = analyze_document_with_ai(
                sent_loc, section_size=1, max_sections=1, llm_client=llm, db_path=db_path
            )
            self.assertEqual(res_part1["status"], "in_progress")
            self.assertEqual(res_part1["lastSectionDone"], 1)

            # B. Reanudación: solo procesa sección 2 y marca completado
            res_part2 = analyze_document_with_ai(
                sent_loc, section_size=1, max_sections=2, llm_client=llm, db_path=db_path
            )
            self.assertEqual(res_part2["status"], "completed")
            self.assertEqual(res_part2["sectionsProcessedNow"], 1)

            # C. Reimportar/analizar el duplicado (mismo sha256): reutiliza sin llamar al LLM
            res_dup = analyze_document_with_ai(
                dup_loc, section_size=1, llm_client=llm, db_path=db_path
            )
            self.assertEqual(res_dup["status"], "reused_completed")
            self.assertEqual(llm.calls, 2)

            # D. Leer el escrito original DESPUÉS de la sentencia
            res_pet = analyze_document_with_ai(
                pet_loc, section_size=1, llm_client=llm, db_path=db_path
            )
            self.assertEqual(res_pet["status"], "completed")
            self.assertEqual(llm.calls, 3)

            # E. Consolidación del Cronista y regeneración de historia_del_expediente.md
            timeline = rebuild_timeline_and_markdown(case_id="c4", db_path=db_path, markdown_path=md_path)
            events = timeline["events"]

            # Deben existir exactamente 2 actuaciones consolidadas (NO 3)
            self.assertEqual(len(events), 2)

            # Orden cronológico: primero 2022 (petición), luego 2024 (sentencia)
            self.assertEqual(events[0]["eventKey"], "peticion_levantamiento_medidas_defensa")
            self.assertEqual(events[1]["eventKey"], "sentencia_primera_instancia")

            # La petición fusionada tiene AMBAS citas (original + mención) y marca discrepancia de fechas
            pet_ev = events[0]
            self.assertTrue(pet_ev["hasOriginalSource"])
            self.assertEqual(len(pet_ev["citations"]), 2)
            self.assertTrue(pet_ev["hasDiscrepancy"])
            self.assertIn("2022-03-15", pet_ev["discrepancyNote"])
            self.assertIn("2022-03-18", pet_ev["discrepancyNote"])

            # historia_del_expediente.md generado correctamente
            self.assertTrue(md_path.exists())
            md_text = md_path.read_text(encoding="utf-8")
            self.assertIn("## Cobertura y pendientes", md_text)
            self.assertIn("Discrepancia", md_text)
            self.assertIn("## Índice de citas verificadas", md_text)

    def test_phase1_batch_replaces_deterministic_seed_and_feeds_overview_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "ExpPhase1"
            c08 = source / "02SegundaInstancia" / "C08TribunalApelacionSentencia"
            c08.mkdir(parents=True)

            doc = pymupdf.open()
            p1 = doc.new_page()
            p1.insert_text((72, 72), "TRIBUNAL SUPERIOR - BOGOTA D.C., 16 DE JUNIO DE 2026")
            p1.insert_text((72, 92), "AVOCASE el conocimiento del recurso de apelacion contra la sentencia.")
            doc.save(c08 / "003AutoAvocaConocimiento.pdf")
            doc.close()

            db_path = tmp_path / "test_phase1.sqlite3"
            inv = scan_expediente(case_id="p1", case_name="Caso Fase 1", source_dir=source, db_path=db_path)
            loc_id = int(inv["items"][0]["id"].replace("loc-", ""))
            extract_location(loc_id, db_path=db_path)

            # Semilla determinista previa
            seed_pilot_extractions_deterministic(case_id="p1", db_path=db_path)
            rebuild_timeline_and_markdown(case_id="p1", db_path=db_path, markdown_path=tmp_path / "h.md")

            # Lote IA Fase 1 reemplaza la semilla determinista y enriquece el mapa panorámico
            fake_llm = ScriptedAnalystLLM(
                [
                    SectionAnalysisOutput(
                        actuaciones=[
                            ExtractedActuacion(
                                event_key="auto_avoca_tribunal_2026",
                                event_date="2026-06-16",
                                date_label="16 de junio de 2026",
                                date_certainty="confirmada",
                                document_date="2026-06-16",
                                actor="Tribunal Superior",
                                action_type="decision",
                                title="Auto que avoca apelación",
                                summary="El Tribunal avoca el conocimiento del recurso de apelación.",
                                is_original_source=True,
                                page=1,
                                line_start=2,
                                line_end=2,
                                quoted_text="AVOCASE el conocimiento del recurso de apelacion contra la sentencia.",
                            ),
                            ExtractedActuacion(
                                event_key="registro_encabezado_tribunal_2026",
                                event_date="2026-06-16",
                                date_label="16 de junio de 2026",
                                date_certainty="confirmada",
                                document_date="2026-06-16",
                                actor="Secretaría del Tribunal",
                                action_type="tramite",
                                title="Encabezado de providencia del Tribunal",
                                summary="Constancia de fecha y despacho del Tribunal Superior.",
                                is_original_source=True,
                                page=1,
                                line_start=1,
                                line_end=1,
                                quoted_text="TRIBUNAL SUPERIOR - BOGOTA D.C., 16 DE JUNIO DE 2026",
                            ),
                        ]
                    )
                ]
            )
            prod_md_before = HISTORY_MD_PATH.read_text(encoding="utf-8") if HISTORY_MD_PATH.exists() else None
            batch_res = run_ai_analysis_batch(
                case_id="p1",
                section_size=6,
                page_strategy="smart",
                llm_client=fake_llm,
                db_path=db_path,
            )
            self.assertEqual(batch_res["completedNow"], 1)
            self.assertEqual(batch_res["extractionsSavedNow"], 2)

            # Aislamiento: usar db_path temporal debe escribir el Markdown junto a db_path, jamás en data/ de producción
            expected_tmp_md = get_history_markdown_path(case_id="p1", db_path=db_path)
            self.assertEqual(expected_tmp_md, tmp_path / "historia_p1.md")
            self.assertTrue(expected_tmp_md.exists())
            tmp_md_text = expected_tmp_md.read_text(encoding="utf-8")
            self.assertIn("Cobertura completa sobre los **1 PDF(s) únicos**", tmp_md_text)
            self.assertNotIn("C03CuadernosJuzgado", tmp_md_text)
            if prod_md_before is not None:
                self.assertEqual(HISTORY_MD_PATH.read_text(encoding="utf-8"), prod_md_before)

            ctx = build_case_overview_context(case_id="p1", scope="all", db_path=db_path)
            self.assertIn("Cronología IA consolidada", ctx)
            self.assertIn("16 de junio de 2026", ctx)
            self.assertIn("Auto que avoca apelación", ctx)


if __name__ == "__main__":
    unittest.main()
