"""Lanzador de escritorio para LawInspector (.exe). Arranca FastAPI + Frontend local y abre el navegador."""

from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

# Asegurar que `app.*` sea importable tanto en modo script como empaquetado con PyInstaller
_BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))
_BACK_DIR = Path(__file__).resolve().parent
if str(_BACK_DIR) not in sys.path:
    sys.path.insert(0, str(_BACK_DIR))


def _configure_safe_logging() -> None:
    """En modo --windowed de PyInstaller stdout/stderr pueden ser None; evitar fallos y guardar launcher.log."""
    log_dir = Path(os.getenv("LAWINSPECTOR_DATA_DIR") or (Path.home() / "LawInspector"))
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "launcher.log"
    except Exception:
        log_file = None

    if sys.stdout is None:
        sys.stdout = open(log_file, "a", encoding="utf-8") if log_file else open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(log_file, "a", encoding="utf-8") if log_file else open(os.devnull, "w", encoding="utf-8")

    handlers: list[logging.Handler] = []
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=handlers or None,
    )
    os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")


def _find_free_port(start: int = 8000, end: int = 8025) -> int:
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 8000


def _wait_for_health(url: str, timeout: float = 25.0) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with opener.open(f"{url}/api/health", timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


def main() -> None:
    _configure_safe_logging()

    parser = argparse.ArgumentParser(description="LawInspector Desktop Launcher")
    parser.add_argument("--headless", action="store_true", help="Ejecutar sin ventana ni abrir navegador (pruebas)")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    from app.config import DEFAULT_SOURCE_DIR, bootstrap_portable_workspace
    from app.db.database import init_db
    from app.main import app as fastapi_app
    import uvicorn

    bootstrap_portable_workspace()
    init_db()

    port = args.port or _find_free_port(8000, 8025)
    url = f"http://127.0.0.1:{port}"

    config = uvicorn.Config(
        fastapi_app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        log_config=None,
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True, name="lawinspector-uvicorn")
    server_thread.start()

    ready = _wait_for_health(url, timeout=25.0)

    if args.headless:
        if not ready:
            sys.exit(1)
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
        return

    if ready:
        webbrowser.open(url)

    # Ventana de estado minimalista (stdlib tkinter, sin consola negra)
    import tkinter as tk

    root = tk.Tk()
    root.title("LawInspector — Asistente de Expedientes")
    root.geometry("490x265")
    root.resizable(False, False)
    root.configure(bg="#0f141c")

    fg_main = "#eef2f7"
    fg_muted = "#9aa7b8"
    accent = "#3b82f6"
    card_bg = "#171f2b"

    frame = tk.Frame(root, bg="#0f141c", padx=20, pady=18)
    frame.pack(fill="both", expand=True)

    tk.Label(
        frame,
        text="LawInspector está activo",
        font=("Segoe UI", 14, "bold"),
        bg="#0f141c",
        fg=fg_main,
    ).pack(anchor="w")

    status_text = (
        f"Aplicación lista en {url} (no cierres esta ventana mientras la uses)."
        if ready
        else "Iniciando servidor local... espera unos segundos y pulsa Abrir."
    )
    tk.Label(
        frame,
        text=status_text,
        font=("Segoe UI", 9),
        bg="#0f141c",
        fg="#4ade80" if ready else "#fbbf24",
        wraplength=440,
        justify="left",
    ).pack(anchor="w", pady=(4, 12))

    info_box = tk.Frame(frame, bg=card_bg, padx=12, pady=10)
    info_box.pack(fill="x", pady=(0, 14))
    tk.Label(
        info_box,
        text="Carpeta para copiar los PDFs del expediente:",
        font=("Segoe UI", 8, "bold"),
        bg=card_bg,
        fg=fg_muted,
    ).pack(anchor="w")
    tk.Label(
        info_box,
        text=str(DEFAULT_SOURCE_DIR),
        font=("Consolas", 8),
        bg=card_bg,
        fg=fg_main,
        wraplength=425,
        justify="left",
    ).pack(anchor="w", pady=(3, 0))

    btn_row = tk.Frame(frame, bg="#0f141c")
    btn_row.pack(fill="x")

    def _open_browser() -> None:
        webbrowser.open(url)

    def _open_folder() -> None:
        DEFAULT_SOURCE_DIR.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(DEFAULT_SOURCE_DIR))  # type: ignore[attr-defined]

    def _shutdown() -> None:
        server.should_exit = True
        root.after(150, root.destroy)

    tk.Button(
        btn_row,
        text="Abrir en navegador",
        command=_open_browser,
        bg=accent,
        fg="#ffffff",
        activebackground="#2563eb",
        activeforeground="#ffffff",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=14,
        pady=7,
        cursor="hand2",
    ).pack(side="left")

    tk.Button(
        btn_row,
        text="Abrir carpeta PDFs",
        command=_open_folder,
        bg=card_bg,
        fg=fg_main,
        activebackground="#243044",
        activeforeground="#ffffff",
        relief="flat",
        font=("Segoe UI", 9),
        padx=12,
        pady=7,
        cursor="hand2",
    ).pack(side="left", padx=(8, 0))

    tk.Button(
        btn_row,
        text="Salir",
        command=_shutdown,
        bg="#3b1d24",
        fg="#fca5a5",
        activebackground="#5b2230",
        activeforeground="#ffffff",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=14,
        pady=7,
        cursor="hand2",
    ).pack(side="right")

    root.protocol("WM_DELETE_WINDOW", _shutdown)
    root.mainloop()


if __name__ == "__main__":
    main()
