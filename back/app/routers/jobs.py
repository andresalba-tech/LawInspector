from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.agents.analyst import list_phase1_key_locations
from app.services.jobs import (
    get_jobs_payload,
    request_pause_job,
    start_ai_analysis_job,
    start_extract_all_job,
    start_full_pipeline_job,
    start_ocr_job,
)

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


class StartOcrJobRequest(BaseModel):
    caseId: str = "extincion-dominio-01"
    cuaderno: Optional[str] = None
    maxPages: int = Field(default=25, ge=1, le=500)


class StartAiAnalysisJobRequest(BaseModel):
    caseId: str = "extincion-dominio-01"
    preset: str = "phase1"
    cuaderno: Optional[str] = None
    sectionSize: int = Field(default=8, ge=2, le=12)
    pageStrategy: str = "smart"
    provider: str = "auto"
    paceSeconds: float = Field(default=2.5, ge=0.0, le=15.0)
    force: bool = False


@router.get("")
def read_jobs_status(case_id: str = Query(default="extincion-dominio-01")):
    return get_jobs_payload(case_id=case_id)


@router.post("/process-all")
def launch_full_pipeline(case_id: str = Query(default="extincion-dominio-01")):
    return start_full_pipeline_job(case_id=case_id)


@router.post("/extract-all")
def launch_extract_all(case_id: str = Query(default="extincion-dominio-01")):
    return start_extract_all_job(case_id=case_id)


@router.post("/ocr")
def launch_ocr_batch(payload: Optional[StartOcrJobRequest] = None):
    req = payload or StartOcrJobRequest()
    try:
        return start_ocr_job(
            case_id=req.caseId,
            cuaderno=req.cuaderno,
            max_pages=req.maxPages,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/phase1-targets")
def preview_phase1_targets(
    case_id: str = Query(default="extincion-dominio-01"),
    preset: str = Query(default="phase1"),
    cuaderno: Optional[str] = Query(default=None),
):
    norm_preset = "all" if preset == "all" else "phase1"
    targets = list_phase1_key_locations(case_id=case_id, cuaderno=cuaderno, preset=norm_preset)
    pending = [t for t in targets if not t["alreadyCompleted"]]
    return {
        "caseId": case_id,
        "preset": norm_preset,
        "cuaderno": cuaderno,
        "totalTargets": len(targets),
        "pendingCount": len(pending),
        "completedCount": len(targets) - len(pending),
        "targets": targets,
    }


@router.post("/analyze")
def launch_ai_analysis(payload: Optional[StartAiAnalysisJobRequest] = None):
    req = payload or StartAiAnalysisJobRequest()
    return start_ai_analysis_job(
        case_id=req.caseId,
        preset=req.preset,
        cuaderno=req.cuaderno,
        section_size=req.sectionSize,
        page_strategy=req.pageStrategy,
        preferred_provider=req.provider,
        pace_seconds=req.paceSeconds,
        force=req.force,
    )


@router.post("/{job_id}/pause")
def pause_running_job(job_id: str):
    paused = request_pause_job(job_id)
    return {"jobId": job_id, "pauseRequested": paused}
