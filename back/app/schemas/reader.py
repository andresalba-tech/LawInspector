from typing import Optional
from pydantic import BaseModel, Field


class ExtractPilotRequest(BaseModel):
    caseId: str = "extincion-dominio-01"
    force: bool = False


class CreateRevisionRequest(BaseModel):
    lines: list[str] = Field(..., min_length=1)
    engine: str = "manual_correction"
    note: Optional[str] = "Corrección de transcripción / OCR"
    folioLabel: Optional[str] = None


class CreateCitationRequest(BaseModel):
    locationId: int
    page: int = Field(..., ge=1)
    lineStart: int = Field(..., ge=1)
    lineEnd: int = Field(..., ge=1)
    versionId: Optional[int] = None
    quotedText: Optional[str] = None
    speaker: Optional[str] = None
    sourceRole: Optional[str] = None
