@echo off
setlocal
echo === 1. Compilando Frontend (Vite) ===
call npm --prefix front run build
if errorlevel 1 exit /b 1

echo === 2. Compilando LawInspector.exe (PyInstaller) ===
back\.venv\Scripts\python.exe -m PyInstaller --noconfirm --workpath installer\build --distpath installer\dist installer\LawInspector.spec
if errorlevel 1 exit /b 1

echo === 3. Preparando config.env para el instalador ===
back\.venv\Scripts\python.exe -c "from pathlib import Path; import sys; sys.path.insert(0,'back'); from app.config import get_gemini_api_key; p=Path('installer/build/config.env'); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(f'GEMINI_API_KEY={get_gemini_api_key()}\nGEMINI_MODEL=gemini-3.5-flash-lite\nGEMINI_VERIFIER_MODEL=gemini-3.5-flash-lite\nGEMINI_FALLBACK_MODELS=gemini-3-flash-preview,gemini-flash-lite-latest,gemini-3.8-flash,gemini-3.7-flash\nLLM_PROVIDER_CHAIN=gemini,groq,openrouter,openai,ollama\nOLLAMA_ENABLED=false\n', encoding='utf-8')"
if errorlevel 1 exit /b 1

echo === 4. Compilando LawInspector_Setup.exe (Inno Setup 6) ===
"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "installer\LawInspector.iss"
if errorlevel 1 exit /b 1

echo.
echo === LISTO: installer\output\LawInspector_Setup.exe ===
endlocal
