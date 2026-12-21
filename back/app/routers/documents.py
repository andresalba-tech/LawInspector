from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from app.schemas.reader import CreateRevisionRequest, ExtractPilotRequest
from app.services.citations import get_page_transcription
from app.services.extractor import (
    create_transcription_revision,
    extract_location,
    extract_pilot_documents,
)
from app.services.ocr import ocr_single_page
from app.services.renderer import render_single_page_pdf

router = APIRouter(prefix="/api/documents", tags=["documents"])


@router.post("/extract-pilot")
def run_pilot_extraction(payload: Optional[ExtractPilotRequest] = None):
    req = payload or ExtractPilotRequest()
    try:
        return extract_pilot_documents(case_id=req.caseId, force=req.force)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/{location_id}/extract")
def run_location_extraction(location_id: int, force: bool = Query(default=False)):
    try:
        return extract_location(location_id=location_id, force=force)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{location_id}/pages/{page_number}")
def read_single_pdf_page(location_id: int, page_number: int):
    try:
        pdf_bytes, filename = render_single_page_pdf(location_id=location_id, page_number=page_number)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, IndexError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.get("/{location_id}/pages/{page_number}/transcription")
def read_page_transcription(
    location_id: int,
    page_number: int,
    version_id: Optional[int] = Query(default=None),
):
    try:
        return get_page_transcription(
            location_id=location_id,
            page_number=page_number,
            version_id=version_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{location_id}/pages/{page_number}/revisions")
def post_transcription_revision(
    location_id: int,
    page_number: int,
    payload: CreateRevisionRequest,
):
    try:
        return create_transcription_revision(
            location_id=location_id,
            page_number=page_number,
            lines_text=payload.lines,
            engine=payload.engine,
            note=payload.note,
            folio_label=payload.folioLabel,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{location_id}/pages/{page_number}/ocr")
def run_single_page_ocr(
    location_id: int,
    page_number: int,
    dpi: int = Query(default=180, ge=100, le=300),
):
    try:
        return ocr_single_page(location_id=location_id, page_number=page_number, dpi=dpi)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (ValueError, IndexError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
