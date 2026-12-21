from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

from app.services.agents.query_agent import (
    AnswerClaim,
    ClaimCitationRef,
    ClaimVerificationItem,
    QueryAgentDraft,
    SemanticVerificationReport,
    answer_question,
)
from app.services.agents.retriever import is_overview_query
from app.services.extractor import extract_location
from app.services.inventory import scan_expediente
from app.services.llm import MultiProviderLLMClient, _fit_prompt_for_local_model


class FakeGeminiClient:
    default_model = "fake-gemini-2.5-flash"

    def __init__(self, draft: QueryAgentDraft, verifier_report: SemanticVerificationReport | None = None):
        self.draft = draft
        self.verifier_report = verifier_report
        self.calls = 0
        self.last_user_prompt = ""

    @property
    def is_configured(self) -> bool:
        return True

    def generate_structured(self, *, response_schema, **kwargs):
        self.calls += 1
        self.last_user_prompt = kwargs.get("user_prompt", "")
        if response_schema is QueryAgentDraft:
            return self.draft
        if response_schema is SemanticVerificationReport:
            return self.verifier_report
        raise AssertionError(f"Unexpected schema: {response_schema}")


class QueryAgentHito3Tests(unittest.TestCase):
    def test_capa1_validation_and_capa2_strict_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "ExpHito3"
            folder = source / "01PrimeraInstancia" / "C02Juzgado"
            folder.mkdir(parents=True)

            doc = pymupdf.open()
            p1 = doc.new_page()
            p1.insert_text((72, 72), "ANTECEDENTES DE LA PETICION")
            p1.insert_text((72, 92), "La Fiscalía solicitó declarar la extinción de dominio del predio.")
            p1.insert_text((72, 112), "La defensa solicitó levantar la medida cautelar.")
            p1.insert_text((72, 140), "RESUELVE:")
            p1.insert_text((72, 160), "PRIMERO: NEGAR la pretensión extintiva de la Fiscalía.")
            doc.save(folder / "SentenciaPiloto.pdf")
            doc.close()

            db_path = tmp_path / "test_hito3.sqlite3"
            inv = scan_expediente(case_id="c3", case_name="Piloto", source_dir=source, db_path=db_path)
            loc_id = int(inv["items"][0]["id"].replace("loc-", ""))
            extract_location(loc_id, db_path=db_path)

            # Simular respuesta de Gemini con:
            # - Claim 0: cita válida (incluso desfasada por 1 línea → Capa 1 debe ajustar a línea real)
            # - Claim 1: cita con fuente inexistente S99 (descartada) + afirmación exagerada que Capa 2 alerta
            fake_draft = QueryAgentDraft(
                claims=[
                    AnswerClaim(
                        statement="El juzgado resolvió negar la pretensión extintiva de la Fiscalía.",
                        citations=[
                            ClaimCitationRef(
                                source_id="S1",
                                line_start=4,  # desfasada 1 línea respecto a L5
                                line_end=4,
                                quoted_text="PRIMERO: NEGAR la pretensión extintiva de la Fiscalía.",
                                speaker="Juzgado",
                                source_role="Decisión original (parte resolutiva)",
                            )
                        ],
                    ),
                    AnswerClaim(
                        statement="El juzgado concedió inmediatamente el levantamiento de la medida cautelar.",
                        citations=[
                            ClaimCitationRef(
                                source_id="S1",
                                line_start=3,
                                line_end=3,
                                quoted_text="La defensa solicitó levantar la medida cautelar.",
                                speaker="Defensa",
                                source_role="Mención en antecedentes",
                            ),
                            ClaimCitationRef(
                                source_id="S99",  # fuente inventada
                                line_start=1,
                                line_end=1,
                                quoted_text="Texto inventado",
                                speaker="Nadie",
                                source_role="Inventado",
                            ),
                        ],
                    ),
                ],
                coverage_note="Se revisó la sentencia piloto de primera instancia.",
            )

            fake_verifier = SemanticVerificationReport(
                verdicts=[
                    ClaimVerificationItem(
                        claim_index=0,
                        verdict="supported",
                        speaker_accurate=True,
                        reason="La parte resolutiva respalda exactamente que el juzgado negó la pretensión.",
                    ),
                    ClaimVerificationItem(
                        claim_index=1,
                        verdict="unsupported",
                        speaker_accurate=False,
                        reason="El pasaje solo muestra la solicitud de la defensa, no una decisión que la conceda.",
                    ),
                ]
            )

            fake_llm = FakeGeminiClient(fake_draft, fake_verifier)
            result = answer_question(
                question="¿Qué pidió la Fiscalía y qué resolvió el juzgado?",
                case_id="c3",
                scope="all",
                strict_mode=True,
                llm_client=fake_llm,
                db_path=db_path,
            )

            # Deben haberse ejecutado 2 llamadas LLM (redactor + auditor Capa 2)
            self.assertEqual(fake_llm.calls, 2)

            # Capa 1: 3 referencias revisadas (S1 válida ajustada, S1 válida, S99 descartada)
            ver = result["verification"]
            self.assertEqual(ver["layer1Checked"], 3)
            self.assertEqual(ver["layer1Verified"], 2)
            self.assertEqual(len(result["citations"]), 2)

            # Verificar que la cita 1 se ajustó a la línea real 5
            first_cit = next(iter(result["citations"].values()))
            self.assertTrue(first_cit["verified"])
            self.assertEqual(first_cit["lineStart"], 5)

            # Capa 2: 1 respaldada y 1 con alerta visible en segments
            self.assertTrue(ver["layer2Ran"])
            self.assertEqual(ver["layer2Supported"], 1)
            self.assertEqual(ver["layer2Flagged"], 1)
            warnings = [s["warning"] for s in result["segments"] if "warning" in s]
            self.assertEqual(len(warnings), 1)
            self.assertIn("unsupported", warnings[0])

    def test_multi_provider_failover_on_503_and_429(self):
        client = MultiProviderLLMClient(
            targets=[
                {"provider": "gemini", "model": "gemini-3.8-flash"},
                {"provider": "ollama", "model": "qwen3.5:4b", "base_url": "http://127.0.0.1:11434"},
            ]
        )

        expected = QueryAgentDraft(
            claims=[AnswerClaim(statement="Respuesta desde respaldo local.", citations=[])],
            coverage_note="Respaldo ejecutado tras 503.",
        )

        def fake_call_target(target, **_kwargs):
            if target["provider"] == "gemini":
                raise RuntimeError("503 UNAVAILABLE: high demand")
            return expected

        client._call_target = fake_call_target  # type: ignore[method-assign]
        out = client.generate_structured(
            system_instruction="sys",
            user_prompt="user",
            response_schema=QueryAgentDraft,
        )
        self.assertEqual(out.claims[0].statement, "Respuesta desde respaldo local.")
        self.assertEqual(client.last_used_provider, "ollama")
        self.assertEqual(client.last_used_model, "qwen3.5:4b")
        self.assertEqual(len(client.fallback_events), 1)

    def test_panoramic_overview_query_retrieves_multi_stage_landmarks_and_spaced_resuelve(self):
        self.assertTrue(is_overview_query("dame la historia que cuentan los documentos"))
        self.assertTrue(is_overview_query("Resumen general del expediente"))
        self.assertFalse(is_overview_query("¿Qué pidió la Fiscalía y qué resolvió el juzgado?"))
        self.assertFalse(is_overview_query("¿Qué decidió la Corte Constitucional sobre un contrato marítimo?"))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "ExpPanorama"
            c01 = source / "01PrimeraInstancia" / "C01Fiscalia"
            c02 = source / "01PrimeraInstancia" / "C02Juzgado"
            c08 = source / "02SegundaInstancia" / "C08TribunalApelacionSentencia"
            c01.mkdir(parents=True)
            c02.mkdir(parents=True)
            c08.mkdir(parents=True)

            # Demanda
            d1 = pymupdf.open()
            p = d1.new_page()
            p.insert_text((72, 72), "DEMANDA DE EXTINCION DE DOMINIO")
            p.insert_text((72, 92), "La Fiscalía presenta demanda sobre varios inmuebles en Bogotá.")
            d1.save(c01 / "007Demanda.pdf")
            d1.close()

            # Sentencia con varias páginas y R E S U E L V E espaciado al final
            d2 = pymupdf.open()
            s1 = d2.new_page()
            s1.insert_text((72, 72), "JUZGADO TERCERO DE EXTINCION DE DOMINIO")
            s1.insert_text((72, 92), "Bogotá DC., 16 de junio de 2026 - Sentencia ordinaria")
            s2 = d2.new_page()
            s2.insert_text((72, 72), "CONSIDERACIONES INTERMEDIAS DEL DESPACHO SOBRE LAS PRUEBAS.")
            s3 = d2.new_page()
            s3.insert_text((72, 72), "R E S U E L V E:")
            s3.insert_text((72, 92), "PRIMERO: NEGAR la pretensión extintiva de la fiscalía.")
            d2.save(c02 / "121Sentencia.pdf")
            d2.close()

            # Tribunal segunda instancia
            d3 = pymupdf.open()
            t1 = d3.new_page()
            t1.insert_text((72, 72), "TRIBUNAL SUPERIOR - AUTO QUE AVOCA CONOCIMIENTO")
            t1.insert_text((72, 92), "Se avoca el conocimiento del recurso de apelación contra la sentencia.")
            d3.save(c08 / "003AutoAvocaConocimiento.pdf")
            d3.close()

            db_path = tmp_path / "test_overview.sqlite3"
            inv = scan_expediente(case_id="c-ov", case_name="Caso Panorama", source_dir=source, db_path=db_path)
            for item in inv["items"]:
                loc_id = int(item["id"].replace("loc-", ""))
                extract_location(loc_id, db_path=db_path)

            fake_draft = QueryAgentDraft(
                claims=[
                    AnswerClaim(
                        statement="El juzgado negó la pretensión extintiva de la Fiscalía.",
                        citations=[
                            ClaimCitationRef(
                                source_id="S3",
                                line_start=2,
                                line_end=2,
                                quoted_text="PRIMERO: NEGAR la pretensión extintiva de la fiscalía.",
                                speaker="Juzgado",
                                source_role="Decisión original (parte resolutiva)",
                            )
                        ],
                    )
                ],
                coverage_note="Síntesis panorámica basada en demanda, sentencia y auto del Tribunal.",
            )
            fake_llm = FakeGeminiClient(fake_draft)
            res = answer_question(
                question="dame la historia que cuentan los documentos",
                case_id="c-ov",
                scope="all",
                llm_client=fake_llm,
                db_path=db_path,
            )

            self.assertEqual(res["queryMode"], "overview")
            self.assertIn("MAPA ESTRUCTURAL DEL EXPEDIENTE", fake_llm.last_user_prompt)
            self.assertIn("007Demanda.pdf", fake_llm.last_user_prompt)
            self.assertIn("R E S U E L V E:", fake_llm.last_user_prompt)
            self.assertIn("003AutoAvocaConocimiento.pdf", fake_llm.last_user_prompt)
            self.assertEqual(res["verification"]["layer1Verified"], 1)

    def test_local_prompt_trimming_preserves_all_stages(self):
        blocks = [
            f"\n\n=== FUENTE S{i} ===\n" + "\n".join(f"[L{j}] Texto largo de etapa {i} linea {j} " + ("x" * 60) for j in range(1, 50))
            for i in range(1, 7)
        ]
        big_prompt = "PREGUNTA GENERAL\n\nMAPA ESTRUCTURAL" + "".join(blocks) + "\n\nINSTRUCCIONES PARA RESPUESTA PANORÁMICA:\nCita S1..S6."
        trimmed = _fit_prompt_for_local_model(big_prompt, max_chars=9_000)
        self.assertLessEqual(len(trimmed), 9_400)
        for i in range(1, 7):
            self.assertIn(f"=== FUENTE S{i} ===", trimmed)
        self.assertIn("INSTRUCCIONES PARA RESPUESTA PANORÁMICA:", trimmed)


if __name__ == "__main__":
    unittest.main()
