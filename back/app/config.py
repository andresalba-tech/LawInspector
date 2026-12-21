import os
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

IS_FROZEN = bool(getattr(sys, "frozen", False))

if IS_FROZEN:
    APP_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
    ROOT_DIR = APP_DIR
    BACK_DIR = APP_DIR
    USER_DATA_DIR = Path(os.getenv("LAWINSPECTOR_DATA_DIR") or (Path.home() / "LawInspector"))
    DATA_DIR = USER_DATA_DIR / "data"
    EXPEDIENTES_DIR = USER_DATA_DIR / "Expedientes"
    DEFAULT_SOURCE_DIR = EXPEDIENTES_DIR / "Expediente Extincion de Dominio"
    ENV_PATH = USER_DATA_DIR / "config.env"
    FRONTEND_DIST_DIR = (BUNDLE_DIR / "front_dist") if (BUNDLE_DIR / "front_dist").exists() else (APP_DIR / "front_dist")
    SEED_DATA_DIR = (APP_DIR / "seed_data") if (APP_DIR / "seed_data").exists() else (BUNDLE_DIR / "seed_data")
else:
    ROOT_DIR = Path(__file__).resolve().parents[2]
    BACK_DIR = Path(__file__).resolve().parents[1]
    APP_DIR = ROOT_DIR
    BUNDLE_DIR = ROOT_DIR
    USER_DATA_DIR = ROOT_DIR
    DATA_DIR = ROOT_DIR / "data"
    EXPEDIENTES_DIR = ROOT_DIR / "OneDrive_2026-11-26"
    DEFAULT_SOURCE_DIR = EXPEDIENTES_DIR / "Expediente Extincion de Dominio"
    ENV_PATH = BACK_DIR / ".env"
    FRONTEND_DIST_DIR = ROOT_DIR / "front" / "dist"
    SEED_DATA_DIR = DATA_DIR

DB_PATH = DATA_DIR / "expedientes.sqlite3"


def reload_env() -> None:
    """Recarga variables de entorno desde config.env (instalado) o back/.env (desarrollo)."""
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=True)
    if not IS_FROZEN and (ROOT_DIR / ".env").exists():
        load_dotenv(ROOT_DIR / ".env", override=False)


def bootstrap_portable_workspace() -> None:
    """
    Prepara la carpeta de trabajo local del usuario en modo instalado (.exe):
    - Crea %USERPROFILE%\\LawInspector\\data y %USERPROFILE%\\LawInspector\\Expedientes\\Expediente Extincion de Dominio (100% local, fuera de OneDrive)
    - Si aún no existe expedientes.sqlite3 en Documentos, copia la base pre-procesada del instalador
    - Crea config.env si no existe
    - Deja un archivo guía LEEME dentro de la carpeta de expedientes
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if IS_FROZEN:
        EXPEDIENTES_DIR.mkdir(parents=True, exist_ok=True)
        DEFAULT_SOURCE_DIR.mkdir(parents=True, exist_ok=True)

        readme_guide = DEFAULT_SOURCE_DIR / "LEEME_PON_AQUI_LOS_PDFS.txt"
        if not readme_guide.exists():
            readme_guide.write_text(
                "============================================================\n"
                "  LawInspector — Carpeta de documentos del expediente\n"
                "============================================================\n\n"
                "Copia o mueve aqui las carpetas del expediente:\n"
                "  - 01PrimeraInstancia\n"
                "  - 02SegundaInstancia\n"
                "  - 03ControlesLegalidad\n\n"
                "Nota: No es necesario copiar los videos pesados (.mp4),\n"
                "porque sus subtitulos ya estan indexados dentro de la app.\n"
                "Con solo copiar los archivos PDF ya podras usar 'Abrir original'.\n\n"
                "Si prefieres dejar los PDFs en otra carpeta (ej. OneDrive),\n"
                "abre LawInspector -> Configuracion y elige tu carpeta.\n",
                encoding="utf-8",
            )

        seed_db = SEED_DATA_DIR / "expedientes.sqlite3"
        if seed_db.exists() and not DB_PATH.exists():
            shutil.copy2(seed_db, DB_PATH)

        seed_md = SEED_DATA_DIR / "historia_del_expediente.md"
        target_md = DATA_DIR / "historia_del_expediente.md"
        if seed_md.exists() and not target_md.exists():
            shutil.copy2(seed_md, target_md)

        if not ENV_PATH.exists():
            seed_env = SEED_DATA_DIR / "config.env"
            if seed_env.exists():
                shutil.copy2(seed_env, ENV_PATH)
            else:
                ENV_PATH.write_text(
                    "# Configuracion de LawInspector\n"
                    "# Puedes pegar tu clave gratuita de Google AI Studio aqui o desde la pantalla Configuracion.\n"
                    "GEMINI_API_KEY=\n"
                    "GEMINI_MODEL=gemini-3.5-flash-lite\n"
                    "GEMINI_VERIFIER_MODEL=gemini-3.5-flash-lite\n"
                    "GEMINI_FALLBACK_MODELS=gemini-3-flash-preview,gemini-flash-lite-latest,gemini-3.8-flash,gemini-3.7-flash\n"
                    "LLM_PROVIDER_CHAIN=gemini,groq,openrouter,openai,ollama\n"
                    "OLLAMA_ENABLED=false\n"
                    "OLLAMA_BASE_URL=http://127.0.0.1:11434\n"
                    "OLLAMA_MODEL=qwen3.5:4b\n",
                    encoding="utf-8",
                )

        # Ajustar root_path inicial del caso pre-cargado si venía con la ruta de otro computador
        if DB_PATH.exists():
            try:
                conn = sqlite3.connect(DB_PATH)
                rows = conn.execute("SELECT id, root_path FROM cases").fetchall()
                for cid, rpath in rows:
                    if not rpath or not Path(rpath).exists():
                        candidate = DEFAULT_SOURCE_DIR if cid == "extincion-dominio-01" else (EXPEDIENTES_DIR / Path(rpath).name if rpath else DEFAULT_SOURCE_DIR)
                        candidate.mkdir(parents=True, exist_ok=True)
                        conn.execute("UPDATE cases SET root_path = ? WHERE id = ?", (str(candidate), cid))
                conn.commit()
                conn.close()
            except Exception:
                pass

    reload_env()


def save_env_settings(updates: dict[str, str]) -> Path:
    """Actualiza claves específicas en ENV_PATH preservando comentarios y recargando os.environ en caliente."""
    ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    remaining = {k: str(v).strip() for k, v in updates.items() if v is not None}
    new_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                val = remaining.pop(key)
                new_lines.append(f"{key}={val}")
                os.environ[key] = val
                continue
        new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")
        os.environ[key] = val

    ENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    reload_env()
    return ENV_PATH


def resolve_case_root_dir(stored_root_path: Optional[str], case_name: Optional[str] = None) -> Path:
    """Resuelve la carpeta raíz real de un expediente con búsqueda portable si el caso vino de otro PC."""
    candidates: list[Path] = []
    if stored_root_path:
        p = Path(stored_root_path)
        candidates.append(p)
        candidates.append(EXPEDIENTES_DIR / p.name)
    if case_name:
        candidates.append(EXPEDIENTES_DIR / case_name)
    candidates.append(DEFAULT_SOURCE_DIR)
    candidates.append(EXPEDIENTES_DIR)

    for cand in candidates:
        if cand.exists() and cand.is_dir():
            return cand
    return Path(stored_root_path) if stored_root_path else DEFAULT_SOURCE_DIR


def resolve_case_file_path(stored_root_path: Optional[str], relative_path: str) -> Path:
    """Localiza un archivo del expediente tolerando que la carpeta raíz se haya movido a Documentos\\LawInspector\\Expedientes."""
    rel = Path(relative_path)
    candidates: list[Path] = []
    if stored_root_path:
        p = Path(stored_root_path)
        candidates.append(p / rel)
        candidates.append(EXPEDIENTES_DIR / p.name / rel)
    candidates.append(DEFAULT_SOURCE_DIR / rel)
    candidates.append(EXPEDIENTES_DIR / rel)

    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand

    # Búsqueda tolerante de 1 nivel dentro de EXPEDIENTES_DIR (por si el usuario pegó una subcarpeta contenedora)
    if EXPEDIENTES_DIR.exists():
        for child in EXPEDIENTES_DIR.iterdir():
            if child.is_dir():
                c1 = child / rel
                if c1.exists() and c1.is_file():
                    return c1
                for grand in child.iterdir():
                    if grand.is_dir():
                        c2 = grand / rel
                        if c2.exists() and c2.is_file():
                            return c2

    return (Path(stored_root_path) / rel) if stored_root_path else (DEFAULT_SOURCE_DIR / rel)


# Cargar variables de entorno al importar
bootstrap_portable_workspace()


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def get_gemini_api_key() -> str:
    return _env("GEMINI_API_KEY")


DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_FALLBACKS = [
    "gemini-3-flash-preview",
    "gemini-flash-lite-latest",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
]


def get_gemini_model() -> str:
    return _env("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)


def get_gemini_verifier_model() -> str:
    return _env("GEMINI_VERIFIER_MODEL") or get_gemini_model()


def get_gemini_fallback_models() -> list[str]:
    raw = _env("GEMINI_FALLBACK_MODELS", "")
    if raw:
        return [m.strip() for m in raw.split(",") if m.strip()]
    primary = get_gemini_model()
    return [m for m in DEFAULT_GEMINI_FALLBACKS if m != primary]


def get_provider_chain_order() -> list[str]:
    raw = _env("LLM_PROVIDER_CHAIN", "gemini,groq,openrouter,openai,ollama")
    return [p.strip().lower() for p in raw.split(",") if p.strip()]


def get_configured_llm_targets() -> list[dict[str, str]]:
    """Construye la cadena ordenada de proveedores/modelos configurados para failover automático."""
    targets: list[dict[str, str]] = []

    for provider in get_provider_chain_order():
        if provider == "gemini" and get_gemini_api_key():
            primary = get_gemini_model()
            targets.append({"provider": "gemini", "model": primary})
            for fb in get_gemini_fallback_models():
                if fb != primary:
                    targets.append({"provider": "gemini", "model": fb})

        elif provider == "openrouter" and _env("OPENROUTER_API_KEY"):
            primary = _env("OPENROUTER_MODEL", "google/gemini-2.5-flash")
            targets.append(
                {
                    "provider": "openrouter",
                    "model": primary,
                    "base_url": _env("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
                    "api_key": _env("OPENROUTER_API_KEY"),
                }
            )
            extra = _env("OPENROUTER_FALLBACK_MODELS")
            for fb in [m.strip() for m in extra.split(",") if m.strip()]:
                if fb != primary:
                    targets.append(
                        {
                            "provider": "openrouter",
                            "model": fb,
                            "base_url": _env("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
                            "api_key": _env("OPENROUTER_API_KEY"),
                        }
                    )

        elif provider == "openai" and _env("OPENAI_API_KEY"):
            targets.append(
                {
                    "provider": "openai",
                    "model": _env("OPENAI_MODEL", "gpt-4.1-mini"),
                    "base_url": _env("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                    "api_key": _env("OPENAI_API_KEY"),
                }
            )

        elif provider == "groq" and _env("GROQ_API_KEY"):
            targets.append(
                {
                    "provider": "groq",
                    "model": _env("GROQ_MODEL", "llama-3.3-70b-versatile"),
                    "base_url": _env("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
                    "api_key": _env("GROQ_API_KEY"),
                }
            )

        elif provider == "ollama" and _env("OLLAMA_ENABLED", "false").lower() in ("1", "true", "yes", "si"):
            targets.append(
                {
                    "provider": "ollama",
                    "model": _env("OLLAMA_MODEL", "qwen2.5:7b"),
                    "base_url": _env("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
                    "api_key": "",
                }
            )

    return targets
