from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import (
    DATA_DIR,
    DB_PATH,
    DEFAULT_SOURCE_DIR,
    ENV_PATH,
    EXPEDIENTES_DIR,
    IS_FROZEN,
    get_configured_llm_targets,
    get_gemini_api_key,
    get_gemini_fallback_models,
    get_gemini_model,
    resolve_case_file_path,
    save_env_settings,
)
from app.db.database import get_connection
from app.services.cases import list_cases

router = APIRouter(prefix="/api/settings", tags=["settings"])


class UpdateLlmSettingsRequest(BaseModel):
    geminiApiKey: Optional[str] = None
    geminiModel: Optional[str] = None
    geminiFallbackModels: Optional[str] = None
    groqApiKey: Optional[str] = None
    openrouterApiKey: Optional[str] = None
    openaiApiKey: Optional[str] = None
    ollamaEnabled: Optional[bool] = None
    ollamaModel: Optional[str] = None


class UpdateCasePathRequest(BaseModel):
    caseId: str = Field(..., min_length=1)
    rootPath: str = Field(..., min_length=2)
    radicado: Optional[str] = None


class OpenFolderRequest(BaseModel):
    path: Optional[str] = None


def _check_case_files_reachable(case_id: str, stored_root_path: str) -> dict[str, object]:
    with get_connection(DB_PATH) as conn:
        sample = conn.execute(
            """
            SELECT relative_path
            FROM file_locations
            WHERE case_id = ? AND missing_on_disk = 0 AND lower(extension) = '.pdf'
            ORDER BY id ASC
            LIMIT 1
            """,
            (case_id,),
        ).fetchone()
    if sample is None:
        return {"filesReachable": Path(stored_root_path).exists(), "resolvedSamplePath": None}
    resolved = resolve_case_file_path(stored_root_path, sample["relative_path"])
    return {
        "filesReachable": resolved.exists(),
        "resolvedSamplePath": str(resolved),
    }


@router.get("")
def get_app_settings():
    cases = list_cases(db_path=DB_PATH)
    enriched_cases = []
    for c in cases:
        reach = _check_case_files_reachable(c["id"], c["rootPath"])
        enriched_cases.append({**c, **reach})

    targets = get_configured_llm_targets()
    key = get_gemini_api_key()
    groq_key = (os.getenv("GROQ_API_KEY") or "").strip()
    openrouter_key = (os.getenv("OPENROUTER_API_KEY") or "").strip()
    openai_key = (os.getenv("OPENAI_API_KEY") or "").strip()

    def _mask(secret: str) -> str:
        if len(secret) >= 12:
            return f"{secret[:6]}...{secret[-4:]}"
        return "configurada" if secret else ""

    return {
        "isPackaged": IS_FROZEN,
        "dataDir": str(DATA_DIR),
        "expedientesDir": str(EXPEDIENTES_DIR),
        "defaultSourceDir": str(DEFAULT_SOURCE_DIR),
        "envPath": str(ENV_PATH),
        "llm": {
            "configured": len(targets) > 0,
            "hasGeminiKey": bool(key),
            "geminiKeyMasked": _mask(key),
            "geminiModel": get_gemini_model(),
            "geminiFallbackModels": ",".join(get_gemini_fallback_models()),
            "hasGroqKey": bool(groq_key),
            "groqKeyMasked": _mask(groq_key),
            "hasOpenrouterKey": bool(openrouter_key),
            "openrouterKeyMasked": _mask(openrouter_key),
            "hasOpenaiKey": bool(openai_key),
            "openaiKeyMasked": _mask(openai_key),
            "ollamaEnabled": (os.getenv("OLLAMA_ENABLED") or "false").strip().lower() in ("1", "true", "yes", "si"),
            "ollamaModel": (os.getenv("OLLAMA_MODEL") or "qwen3.5:4b").strip(),
            "targets": [{"provider": t["provider"], "model": t["model"]} for t in targets],
        },
        "cases": enriched_cases,
    }


@router.post("/llm")
def update_llm_settings(payload: UpdateLlmSettingsRequest):
    updates: dict[str, str] = {}
    if payload.geminiApiKey is not None and payload.geminiApiKey.strip():
        updates["GEMINI_API_KEY"] = payload.geminiApiKey.strip()
    if payload.geminiModel is not None and payload.geminiModel.strip():
        updates["GEMINI_MODEL"] = payload.geminiModel.strip()
        updates["GEMINI_VERIFIER_MODEL"] = payload.geminiModel.strip()
    if payload.geminiFallbackModels is not None:
        updates["GEMINI_FALLBACK_MODELS"] = payload.geminiFallbackModels.strip()
    if payload.groqApiKey is not None and payload.groqApiKey.strip():
        updates["GROQ_API_KEY"] = payload.groqApiKey.strip()
    if payload.openrouterApiKey is not None and payload.openrouterApiKey.strip():
        updates["OPENROUTER_API_KEY"] = payload.openrouterApiKey.strip()
    if payload.openaiApiKey is not None and payload.openaiApiKey.strip():
        updates["OPENAI_API_KEY"] = payload.openaiApiKey.strip()
    if payload.ollamaEnabled is not None:
        updates["OLLAMA_ENABLED"] = "true" if payload.ollamaEnabled else "false"
    if payload.ollamaModel is not None and payload.ollamaModel.strip():
        updates["OLLAMA_MODEL"] = payload.ollamaModel.strip()

    if updates:
        save_env_settings(updates)
    return get_app_settings()


@router.post("/case-path")
def update_case_path(payload: UpdateCasePathRequest):
    folder = Path(payload.rootPath.strip())
    if not folder.exists() or not folder.is_dir():
        raise HTTPException(status_code=400, detail=f"La carpeta indicada no existe: {folder}")

    with get_connection(DB_PATH) as conn:
        existing = conn.execute("SELECT id FROM cases WHERE id = ?", (payload.caseId,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Expediente no encontrado: {payload.caseId}")
        if payload.radicado is not None:
            conn.execute(
                "UPDATE cases SET root_path = ?, radicado = ? WHERE id = ?",
                (str(folder.resolve()), payload.radicado.strip() or None, payload.caseId),
            )
        else:
            conn.execute(
                "UPDATE cases SET root_path = ? WHERE id = ?",
                (str(folder.resolve()), payload.caseId),
            )
    return get_app_settings()


@router.post("/open-folder")
def open_local_folder(payload: Optional[OpenFolderRequest] = None):
    target = Path(payload.path) if (payload and payload.path) else DEFAULT_SOURCE_DIR
    if not target.exists():
        target.mkdir(parents=True, exist_ok=True)
    try:
        if hasattr(os, "startfile"):
            os.startfile(str(target))  # type: ignore[attr-defined]
            return {"opened": True, "path": str(target)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"No se pudo abrir la carpeta: {exc}") from exc
    return {"opened": False, "path": str(target)}


@router.post("/pick-folder")
def pick_local_folder():
    """Abre el selector nativo de carpetas de forma segura por hilos (WinForms en Windows, Tk fuera de Windows)."""
    initial = str(DEFAULT_SOURCE_DIR if DEFAULT_SOURCE_DIR.exists() else EXPEDIENTES_DIR)

    if os.name == "nt":
        escaped_initial = initial.replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$dlg.Description = 'Selecciona la carpeta donde estan los PDFs del expediente'; "
            "$dlg.ShowNewFolderButton = $true; "
            f"if (Test-Path -LiteralPath '{escaped_initial}') {{ $dlg.SelectedPath = '{escaped_initial}'; }} "
            "$owner = New-Object System.Windows.Forms.Form; "
            "$owner.TopMost = $true; "
            "$owner.StartPosition = 'CenterScreen'; "
            "if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { "
            "  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "  Write-Output $dlg.SelectedPath; "
            "} "
            "$owner.Dispose();"
        )
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=115,
                creationflags=creationflags,
            )
            if proc.returncode == 0:
                selected = (proc.stdout or "").strip()
                return {"selected": selected or None}
            raise RuntimeError((proc.stderr or f"exit code {proc.returncode}").strip())
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(status_code=408, detail="Tiempo de espera agotado al seleccionar carpeta.") from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"No se pudo abrir el selector de carpetas: {exc}") from exc

    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        selected = filedialog.askdirectory(
            title="Selecciona la carpeta donde están los PDFs del expediente",
            initialdir=initial,
        )
        root.destroy()
        return {"selected": selected or None}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"No se pudo abrir el selector de carpetas: {exc}") from exc
