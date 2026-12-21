from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.schemas.reader import CreateCitationRequest
from app.services.citations import create_citation, resolve_citation
from app.services.search import search_literal

router = APIRouter(tags=["search-and-citations"])


@router.get("/api/search")
def search_documents(
    q: str = Query(..., min_length=1),
    case_id: str = Query(default="extincion-dominio-01"),
    scope: str = Query(default="all"),
    location_id: Optional[int] = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
):
    return search_literal(
        query=q,
        case_id=case_id,
        scope=scope,
        location_id=location_id,
        limit=limit,
    )


@router.post("/api/citations")
def create_verified_citation(payload: CreateCitationRequest):
    try:
        return create_citation(
            location_id=payload.locationId,
            page_number=payload.page,
            line_start=payload.lineStart,
            line_end=payload.lineEnd,
            version_id=payload.versionId,
            quoted_text=payload.quotedText,
            speaker=payload.speaker,
            source_role=payload.sourceRole,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/citations/{citation_id}")
def get_verified_citation(citation_id: str):
    try:
        return resolve_citation(citation_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
