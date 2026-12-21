from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.schemas.inventory import InventoryResponse, ScanRequest
from app.services.inventory import get_inventory_report, scan_expediente

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


@router.get("", response_model=InventoryResponse)
def read_inventory(case_id: str = Query(default="extincion-dominio-01")):
    return get_inventory_report(case_id=case_id)


@router.post("/scan", response_model=InventoryResponse)
def trigger_inventory_scan(payload: Optional[ScanRequest] = None):
    req = payload or ScanRequest()
    source_path = Path(req.sourceDir) if req.sourceDir else None
    try:
        return scan_expediente(
            case_id=req.caseId,
            case_name=req.caseName,
            source_dir=source_path,
            force_rehash=req.forceRehash,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
