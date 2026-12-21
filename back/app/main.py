from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import FRONTEND_DIST_DIR, bootstrap_portable_workspace
from app.db.database import init_db
from app.routers.cases import router as cases_router
from app.routers.chat import router as chat_router
from app.routers.documents import router as documents_router
from app.routers.inventory import router as inventory_router
from app.routers.jobs import router as jobs_router
from app.routers.search import router as search_router
from app.routers.settings import router as settings_router
from app.routers.timeline import router as timeline_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    bootstrap_portable_workspace()
    init_db()
    yield


app = FastAPI(
    title="LawInspector API",
    description="Asistente de análisis de expedientes judiciales con trazabilidad verificable.",
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(cases_router)
app.include_router(inventory_router)
app.include_router(documents_router)
app.include_router(search_router)
app.include_router(chat_router)
app.include_router(timeline_router)
app.include_router(jobs_router)
app.include_router(settings_router)


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": "law-inspector-back", "milestone": "complete"}


# Servir el frontend compilado (front/dist o front_dist empaquetado en .exe) desde el mismo puerto
_assets_dir = FRONTEND_DIST_DIR / "assets"
if _assets_dir.exists():
    app.mount("/assets", StaticFiles(directory=str(_assets_dir)), name="frontend-assets")


@app.get("/{full_path:path}", include_in_schema=False)
def serve_frontend_spa(full_path: str):
    if full_path.startswith("api/") or full_path == "api":
        raise HTTPException(status_code=404, detail="Endpoint API no encontrado.")
    index_file = FRONTEND_DIST_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(
            status_code=404,
            detail="Frontend no compilado aún. Ejecuta `npm --prefix front run build`.",
        )
    candidate = (FRONTEND_DIST_DIR / full_path).resolve()
    if full_path and candidate.is_file() and FRONTEND_DIST_DIR.resolve() in candidate.parents:
        return FileResponse(candidate)
    return FileResponse(index_file)
