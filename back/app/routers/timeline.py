from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.services.agents.analyst import (
    analyze_document_with_ai,
    seed_pilot_extractions_deterministic,
)
from app.services.agents.chronicler import (
    get_history_markdown_path,
    get_timeline_payload,
    rebuild_timeline_and_markdown,
)
from app.services.llm import LLMNotConfiguredError

router = APIRouter(prefix="/api/timeline", tags=["timeline"])


class AnalyzeDocRequest(BaseModel):
    sectionSize: int = 4
    maxSections: Optional[int] = 2
    provider: str = "auto"
    force: bool = False


@router.get("")
def read_timeline(case_id: str = Query(default="extincion-dominio-01")):
    return get_timeline_payload(case_id=case_id)


@router.post("/seed-pilot")
def run_seed_pilot_timeline(case_id: str = Query(default="extincion-dominio-01")):
    seed_pilot_extractions_deterministic(case_id=case_id)
    return rebuild_timeline_and_markdown(case_id=case_id)


@router.post("/analyze-document/{location_id}")
def run_ai_document_analysis(location_id: int, payload: Optional[AnalyzeDocRequest] = None):
    req = payload or AnalyzeDocRequest()
    try:
        analysis = analyze_document_with_ai(
            location_id=location_id,
            section_size=req.sectionSize,
            max_sections=req.maxSections,
            preferred_provider=req.provider,
            force=req.force,
        )
        target_case_id = analysis.get("caseId") or "extincion-dominio-01"
        timeline = rebuild_timeline_and_markdown(case_id=target_case_id)
        return {"analysis": analysis, "timeline": timeline}
    except LLMNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Error en análisis documental: {exc}") from exc


@router.post("/rebuild")
def run_rebuild_timeline(case_id: str = Query(default="extincion-dominio-01")):
    return rebuild_timeline_and_markdown(case_id=case_id)


@router.get("/markdown")
def read_history_markdown(case_id: str = Query(default="extincion-dominio-01")):
    md_path = get_history_markdown_path(case_id=case_id)
    if not md_path.exists():
        rebuild_timeline_and_markdown(case_id=case_id, markdown_path=md_path)
    return {
        "path": str(md_path),
        "content": md_path.read_text(encoding="utf-8"),
    }
