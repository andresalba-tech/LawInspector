@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Iniciando OCR local completo de LawInspector ===
echo (Puedes cerrar o presionar Ctrl+C en cualquier momento; guarda avance por pagina.)
echo.
"back\.venv\Scripts\python.exe" "back\run_ocr_batch.py" --max-pages 3000
echo.
pause
