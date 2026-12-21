import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from app.config import DATA_DIR, DB_PATH

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    radicado TEXT,
    root_path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_scanned_at TEXT
);

CREATE TABLE IF NOT EXISTS file_blobs (
    sha256 TEXT PRIMARY KEY,
    size_bytes INTEGER NOT NULL,
    extension TEXT NOT NULL,
    mime_type TEXT,
    page_count INTEGER,
    text_pages INTEGER,
    scanned_pages INTEGER,
    needs_ocr INTEGER NOT NULL DEFAULT 0,
    pdf_valid INTEGER,
    srt_segments INTEGER,
    xlsm_entries INTEGER,
    url_target TEXT,
    inspection_error TEXT,
    first_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS file_locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    relative_path TEXT NOT NULL,
    folder_path TEXT NOT NULL,
    instance_name TEXT,
    cuaderno_name TEXT,
    file_name TEXT NOT NULL,
    extension TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    file_mtime TEXT,
    blob_sha256 TEXT REFERENCES file_blobs(sha256),
    is_empty_dir INTEGER NOT NULL DEFAULT 0,
    paired_srt_path TEXT,
    status TEXT NOT NULL,
    note TEXT,
    missing_on_disk INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE(case_id, relative_path)
);

CREATE INDEX IF NOT EXISTS idx_file_locations_case ON file_locations(case_id);
CREATE INDEX IF NOT EXISTS idx_file_locations_blob ON file_locations(blob_sha256);
CREATE INDEX IF NOT EXISTS idx_file_locations_status ON file_locations(status);

CREATE TABLE IF NOT EXISTS judicial_index_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    source_xlsm_path TEXT NOT NULL,
    row_number INTEGER NOT NULL,
    document_name TEXT,
    creation_date TEXT,
    incorporation_date TEXT,
    order_num TEXT,
    page_count TEXT,
    folio_start TEXT,
    folio_end TEXT,
    format_label TEXT,
    size_label TEXT,
    origin_label TEXT,
    observation TEXT
);

CREATE INDEX IF NOT EXISTS idx_judicial_index_case ON judicial_index_entries(case_id);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    total_locations INTEGER DEFAULT 0,
    unique_blobs INTEGER DEFAULT 0,
    total_pages INTEGER DEFAULT 0,
    scanned_pages INTEGER DEFAULT 0,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    blob_sha256 TEXT NOT NULL REFERENCES file_blobs(sha256) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    folio_label TEXT,
    status TEXT NOT NULL,
    char_count INTEGER NOT NULL DEFAULT 0,
    active_version_id INTEGER,
    updated_at TEXT NOT NULL,
    UNIQUE(blob_sha256, page_number)
);

CREATE INDEX IF NOT EXISTS idx_pages_blob ON pages(blob_sha256);

CREATE TABLE IF NOT EXISTS transcription_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    version_label TEXT NOT NULL,
    engine TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    note TEXT,
    UNIQUE(page_id, version_number)
);

CREATE INDEX IF NOT EXISTS idx_versions_page ON transcription_versions(page_id);

CREATE TABLE IF NOT EXISTS transcription_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL REFERENCES transcription_versions(id) ON DELETE CASCADE,
    line_number INTEGER NOT NULL,
    text TEXT NOT NULL,
    timestamp_start TEXT,
    timestamp_end TEXT,
    bbox_json TEXT,
    UNIQUE(version_id, line_number)
);

CREATE INDEX IF NOT EXISTS idx_lines_version ON transcription_lines(version_id);

CREATE VIRTUAL TABLE IF NOT EXISTS lines_fts USING fts5(
    text,
    blob_sha256 UNINDEXED,
    page_number UNINDEXED,
    version_id UNINDEXED,
    line_number UNINDEXED,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS citations (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    location_id INTEGER NOT NULL REFERENCES file_locations(id) ON DELETE CASCADE,
    version_id INTEGER NOT NULL REFERENCES transcription_versions(id),
    page_number INTEGER NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL,
    quoted_text TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    speaker TEXT,
    source_role TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_citations_case ON citations(case_id);
CREATE INDEX IF NOT EXISTS idx_citations_location ON citations(location_id);

CREATE TABLE IF NOT EXISTS document_analysis_status (
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    blob_sha256 TEXT NOT NULL REFERENCES file_blobs(sha256) ON DELETE CASCADE,
    location_id INTEGER NOT NULL REFERENCES file_locations(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    last_section_done INTEGER NOT NULL DEFAULT 0,
    total_sections INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'ai',
    error_message TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (case_id, blob_sha256)
);

CREATE TABLE IF NOT EXISTS document_extractions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    location_id INTEGER NOT NULL REFERENCES file_locations(id) ON DELETE CASCADE,
    blob_sha256 TEXT NOT NULL REFERENCES file_blobs(sha256) ON DELETE CASCADE,
    section_index INTEGER NOT NULL DEFAULT 1,
    event_key TEXT NOT NULL,
    event_date TEXT,
    date_label TEXT NOT NULL,
    date_certainty TEXT NOT NULL,
    document_date TEXT,
    stage TEXT NOT NULL,
    actor TEXT NOT NULL,
    action_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    property_ref TEXT,
    is_original_source INTEGER NOT NULL DEFAULT 1,
    citation_id TEXT REFERENCES citations(id),
    extractor_mode TEXT NOT NULL DEFAULT 'ai',
    provider_model TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(case_id, blob_sha256, section_index, event_key)
);

CREATE INDEX IF NOT EXISTS idx_doc_extractions_case ON document_extractions(case_id);
CREATE INDEX IF NOT EXISTS idx_doc_extractions_key ON document_extractions(case_id, event_key);

CREATE TABLE IF NOT EXISTS timeline_events (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    event_key TEXT NOT NULL,
    sort_date TEXT NOT NULL,
    date_label TEXT NOT NULL,
    date_certainty TEXT NOT NULL,
    has_discrepancy INTEGER NOT NULL DEFAULT 0,
    discrepancy_note TEXT,
    stage TEXT NOT NULL,
    actor TEXT NOT NULL,
    action_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    property_ref TEXT,
    has_original_source INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    UNIQUE(case_id, event_key)
);

CREATE TABLE IF NOT EXISTS timeline_event_citations (
    event_id TEXT NOT NULL REFERENCES timeline_events(id) ON DELETE CASCADE,
    citation_id TEXT NOT NULL REFERENCES citations(id) ON DELETE CASCADE,
    is_original_source INTEGER NOT NULL DEFAULT 1,
    source_date_label TEXT,
    PRIMARY KEY (event_id, citation_id)
);

CREATE TABLE IF NOT EXISTS background_jobs (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    job_type TEXT NOT NULL,
    status TEXT NOT NULL,
    processed_items INTEGER NOT NULL DEFAULT 0,
    total_items INTEGER NOT NULL DEFAULT 0,
    current_item TEXT,
    summary_text TEXT,
    error_message TEXT,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_jobs_case ON background_jobs(case_id, started_at DESC);
"""


_INITIALIZED_DBS: set[Path] = set()


def init_db(db_path: Path = DB_PATH, force: bool = False) -> None:
    resolved = db_path.resolve()
    if not force and resolved in _INITIALIZED_DBS and resolved.exists():
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(resolved) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    _INITIALIZED_DBS.add(resolved)


@contextmanager
def get_connection(db_path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    init_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
