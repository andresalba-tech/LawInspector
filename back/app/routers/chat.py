from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.config import get_gemini_api_key
from app.services.agents.query_agent import answer_question, get_chat_status
from app.services.llm import LLMNotConfiguredError

router = APIRouter(prefix="/api/chat", tags=["chat"])


class AskRequest(BaseModel):
    question: str = Field(..., min_length=2)
    scope: str = "all"
    strictMode: bool = False
    provider: str = "auto"
    caseId: str = "extincion-dominio-01"


@router.get("/status")
def read_chat_status(case_id: str = Query(default="extincion-dominio-01")):
    return get_chat_status(case_id=case_id)


@router.get("/models")
def list_available_gemini_models():
    api_key = get_gemini_api_key()
    if not api_key:
        raise HTTPException(status_code=503, detail="Falta GEMINI_API_KEY en back/.env.")
    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        models = []
        for m in client.models.list():
            name = getattr(m, "name", "")
            actions = getattr(m, "supported_actions", None) or []
            if "generateContent" in actions or not actions:
                models.append(name.replace("models/", ""))
        return {"models": models}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"No se pudieron listar modelos: {exc}") from exc


@router.post("/ask")
def ask_chat(payload: AskRequest):
    try:
        return answer_question(
            question=payload.question,
            case_id=payload.caseId,
            scope=payload.scope,
            strict_mode=payload.strictMode,
            preferred_provider=payload.provider,
        )
    except LLMNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        msg = str(exc)
        if ("503" in msg or "504" in msg or "UNAVAILABLE" in msg or "DEADLINE_EXCEEDED" in msg) and (
            "Todos los proveedores/modelos configurados fallaron" in msg
        ):
            raise HTTPException(
                status_code=503,
                detail=(
                    "Los servidores de IA en la nube (Gemini) están experimentando un pico temporal de demanda (503/504). "
                    "Intenta de nuevo en unos segundos, agrega una clave de respaldo en la nube (Groq/OpenRouter/OpenAI) en Configuración, "
                    "o usa «Búsqueda exacta» mientras tanto."
                ),
            ) from exc
        raise HTTPException(status_code=502, detail=f"Error consultando el proveedor LLM: {msg}") from exc
