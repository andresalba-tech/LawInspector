from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

from app.services.agents.query_agent import (
    AnswerClaim,
    ClaimCitationRef,
    QueryAgentDraft,
    answer_question,
)
from app.services.cases import import_case_folder, list_cases
from app.services.extractor import extract_location
from app.services.renderer import render_single_page_pdf
from app.services.search import search_literal


class CrossProcessFakeLLM:
    last_used_provider = "fake"
    last_used_model = "fake-cross-process"
    default_model = "fake-cross-process"
    fallback_events = []

    def __init__(self):
        self.last_prompt = ""

    def generate_structured(self, *, user_prompt, **_kwargs):
        self.last_prompt = user_prompt
        s1_is_pert = "=== FUENTE S1 ===\nProceso: Pertenencia Ejemplo" in user_prompt
        ext_src = "S2" if s1_is_pert else "S1"
        pert_src = "S1" if s1_is_pert else "S2"
        return QueryAgentDraft(
            claims=[
                AnswerClaim(
                    statement=(
                        "En el expediente de Extinción de Dominio se describe el predio de mayor extensión "
                        "con matrícula 50C-987654 (área total 1.200 m2)."
                    ),
                    citations=[
                        ClaimCitationRef(
                            source_id=ext_src,
                            line_start=2,
                            line_end=2,
                            quoted_text="Predio de mayor extensión matrícula 50C-987654 con área total de 1200 m2.",
                            speaker="Fiscalía",
                            source_role="Descripción en extinción de dominio",
                        )
                    ],
                ),
                AnswerClaim(
                    statement=(
                        "En el proceso de Pertenencia, la parte demandante reclama únicamente la porción norte (20%, 240 m2) "
                        "dentro de la misma matrícula 50C-987654; la coincidencia de porciones exige cotejo de linderos."
                    ),
                    citations=[
                        ClaimCitationRef(
                            source_id=pert_src,
                            line_start=2,
                            line_end=2,
                            quoted_text="El demandante reclama por pertenencia la porción norte (240 m2) en matrícula 50C-987654.",
                            speaker="Demandante",
                            source_role="Descripción en proceso de pertenencia",
                        )
                    ],
                ),
            ],
            coverage_note="Se compararon en paralelo las descripciones de ambos procesos conservando su radicado.",
        )


class CrossProcessHito6Tests(unittest.TestCase):
    def test_cross_case_comparison_preserves_radicados_and_opens_both_originals(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ext_dir = tmp_path / "Extincion" / "01PrimeraInstancia" / "C01Fiscalia"
            pert_dir = tmp_path / "PertenenciaEjemplo" / "01Demanda"
            ext_dir.mkdir(parents=True)
            pert_dir.mkdir(parents=True)

            d1 = pymupdf.open()
            p1 = d1.new_page()
            p1.insert_text((72, 72), "EXPEDIENTE EXTINCION DE DOMINIO")
            p1.insert_text((72, 92), "Predio de mayor extensión matrícula 50C-987654 con área total de 1200 m2.")
            d1.save(ext_dir / "DescripcionExtincion.pdf")
            d1.close()

            d2 = pymupdf.open()
            p2 = d2.new_page()
            p2.insert_text((72, 72), "DEMANDA DE PERTENENCIA JUZGADO CIVIL DE EJEMPLO")
            p2.insert_text((72, 92), "El demandante reclama por pertenencia la porción norte (240 m2) en matrícula 50C-987654.")
            d2.save(pert_dir / "DemandaPertenenciaEjemplo.pdf")
            d2.close()

            db_path = tmp_path / "hito6.sqlite3"
            r1 = import_case_folder(
                name="Extinción de Dominio",
                radicado="00000-2024-00001",
                root_path=str(tmp_path / "Extincion"),
                case_id="extincion-01",
                db_path=db_path,
            )
            r2 = import_case_folder(
                name="Pertenencia Ejemplo",
                radicado="00000-2024-00002",
                root_path=str(tmp_path / "PertenenciaEjemplo"),
                case_id="pertenencia-01",
                db_path=db_path,
            )

            cases = list_cases(db_path=db_path)
            self.assertEqual(len(cases), 2)

            loc1 = int(r1["inventory"]["items"][0]["id"].replace("loc-", ""))
            loc2 = int(r2["inventory"]["items"][0]["id"].replace("loc-", ""))
            extract_location(loc1, db_path=db_path)
            extract_location(loc2, db_path=db_path)

            # Búsqueda literal cruzando TODOS los expedientes
            cross_hits = search_literal("50C-987654", case_id="ALL", db_path=db_path)
            self.assertEqual(cross_hits["totalMatches"], 2)
            found_cases = {m["caseId"]: m["caseRadicado"] for m in cross_hits["matches"]}
            self.assertEqual(found_cases["extincion-01"], "00000-2024-00001")
            self.assertEqual(found_cases["pertenencia-01"], "00000-2024-00002")

            # Consulta IA cruzada: conserva radicados y permite abrir ambos originales
            fake_llm = CrossProcessFakeLLM()
            ans = answer_question(
                question="Compara la porción reclamada en pertenencia con el inmueble de matrícula 50C-987654",
                case_id="ALL",
                llm_client=fake_llm,
                db_path=db_path,
            )
            self.assertIn("00000-2024-00001", fake_llm.last_prompt)
            self.assertIn("00000-2024-00002", fake_llm.last_prompt)
            self.assertEqual(len(ans["citations"]), 2)
            self.assertEqual(ans["verification"]["layer1Verified"], 2)

            cited_case_names = {c["caseName"] for c in ans["citations"].values()}
            self.assertEqual(cited_case_names, {"Extinción de Dominio", "Pertenencia Ejemplo"})

            # Ambos originales abren su página 1 como PDF válido
            for c in ans["citations"].values():
                pdf_bytes, _ = render_single_page_pdf(c["locationId"], c["page"], db_path=db_path)
                self.assertTrue(pdf_bytes.startswith(b"%PDF-"))

            # Pregunta cuya respuesta falta (criterio Hito 5): no inventa resultados
            missing = answer_question(
                question="¿Qué decidió la Corte Constitucional sobre un contrato marítimo en Cartagena?",
                case_id="ALL",
                llm_client=fake_llm,
                db_path=db_path,
            )
            self.assertEqual(len(missing["citations"]), 0)
            self.assertIn("No encontré", missing["segments"][0]["text"])


if __name__ == "__main__":
    unittest.main()
