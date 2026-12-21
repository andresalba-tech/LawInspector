from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.cases import import_case_folder, list_cases

router = APIRouter(prefix="/api/cases", tags=["cases"])


class ImportCaseRequest(BaseModel):
    name: str = Field(..., min_length=2)
    rootPath: str = Field(..., min_length=2)
    radicado: Optional[str] = None
    caseId: Optional[str] = None
    scanNow: bool = True


@router.get("")
def get_all_cases():
    return {"cases": list_cases()}


@router.post("/import")
def create_or_import_case(payload: ImportCaseRequest):
    try:
        return import_case_folder(
            name=payload.name,
            root_path=payload.rootPath,
            radicado=payload.radicado,
            case_id=payload.caseId,
            scan_now=payload.scanNow,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
