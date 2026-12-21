from typing import Optional
from pydantic import BaseModel


class InventorySummary(BaseModel):
    caseId: str
    caseName: str
    rootPath: str
    lastScannedAt: Optional[str] = None
    totalLocations: int
    uniqueFiles: int
    duplicateLocations: int
    emptyDirs: int
    totalSizeMB: float
    pdfs: int
    pdfValid: int
    pdfInvalid: int
    totalPages: int
    textPages: int
    scannedPages: int
    pdfsNativeText: int
    pdfsNeedsOcr: int
    pdfsMixedOcr: int
    largePdfsOver150MB: int
    videos: int
    videosWithSrt: int
    subtitles: int
    indicesXlsm: int
    xlsmTotalEntries: int
    urlShortcuts: int


class InventoryItem(BaseModel):
    id: str
    name: str
    relativePath: str
    folder: str
    instanceName: Optional[str] = None
    cuadernoName: Optional[str] = None
    format: str
    extension: str
    sizeMB: float
    sizeBytes: int
    fileMtime: Optional[str] = None
    sha256: Optional[str] = None
    duplicateCount: int = 1
    pages: str
    pageCount: Optional[int] = None
    textPages: Optional[int] = None
    scannedPages: Optional[int] = None
    status: str
    statusCode: str
    note: str
    urlTarget: Optional[str] = None
    pairedSrtPath: Optional[str] = None


class FolderBreakdown(BaseModel):
    instanceName: str
    cuadernoName: str
    fileCount: int
    pdfCount: int
    totalPages: int
    scannedPages: int
    sizeMB: float


class DuplicateGroup(BaseModel):
    sha256: str
    sizeMB: float
    count: int
    paths: list[str]


class JudicialIndexSummary(BaseModel):
    sourceXlsmPath: str
    cuadernoName: Optional[str] = None
    entriesCount: int


class InventoryResponse(BaseModel):
    summary: InventorySummary
    folders: list[FolderBreakdown]
    duplicates: list[DuplicateGroup]
    judicialIndices: list[JudicialIndexSummary]
    items: list[InventoryItem]


class ScanRequest(BaseModel):
    caseId: str = "extincion-dominio-01"
    caseName: str = "Expediente Extinción de Dominio"
    sourceDir: Optional[str] = None
    forceRehash: bool = False
