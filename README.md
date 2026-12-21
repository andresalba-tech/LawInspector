# LawInspector — Asistente de Análisis de Expedientes Judiciales

Aplicación local para importar expedientes judiciales completos, leer documentos escaneados con OCR local, construir la cronología procesal con IA y consultar el caso en lenguaje sencillo con **citas verificables** al archivo, página y líneas exactas del original.

## Arquitectura

- **`back/` (Python + FastAPI + SQLite FTS5):**
  - Inventario recursivo por huella SHA-256 (sin duplicar trabajo en archivos repetidos), lectura de índices `.xlsm` sin macros y emparejamiento `.mp4` ↔ `.srt`.
  - Extracción página a página con líneas numeradas fijas (`v1`, `v2`...) y OCR local gratuito con **RapidOCR**.
  - Búsqueda exacta (SQLite FTS5 sin tildes) + **Agente de Consultas multiproveedor** con **consultas focalizadas y panorámicas** (`Gemini`, `OpenRouter`, `OpenAI`, `Groq`, `Ollama local` con cambio automático ante `429`/`503`).
  - **Doble capa de verificación:** validación determinista en Python siempre activa + segunda revisión opcional («Doble verificación»).
  - **Analista y Cronista (Fase 1 / Fase 2):** jobs reanudables por cuaderno o expediente completo con consolidación cronológica incremental, detección de discrepancias de fechas y generación de `data/historia_del_expediente.md` (y archivos separados `historia_<case_id>.md` para expedientes adicionales).
  - **Soporte multiexpediente / cruce entre procesos:** permite importar expedientes adicionales (p. ej. procesos de pertenencia) y consultar conservando el radicado de cada fuente.
  - **Lanzador de escritorio (`back/launcher.py`):** levanta FastAPI + frontend compilado y abre el navegador con una ventana de estado minimalista sin consola.
- **`front/` (React + Vite en JavaScript, dark mode):**
  - **Consultas:** chat estilo Perplexity con citas `[1]` (1 clic: vista previa literal; doble clic o «Abrir original»: visor lateral de 1 sola página del PDF + líneas fijas resaltadas).
  - **Documentos:** inventario con barra de cobertura, filtros, selector de proceso, visor directo y botón único **«Procesar expediente»** (con pausa/reanudación).
  - **Cronología:** línea de tiempo ordenada por fechas con alertas de incertidumbre/discrepancias, ejecución de **Analista IA** (Fase 1, Fase 2 o por cuaderno) y vista de `historia_del_expediente.md`.
  - **Configuración:** administración visual de carpetas de PDFs (con selector nativo de Windows), clave/modelo de Gemini, motor local Ollama e importación de nuevos expedientes.
- **`installer/` (PyInstaller + Inno Setup 6):** genera el instalador portable para Windows (`installer/output/LawInspector_Setup.exe`).
- **`data/` (ignorado en Git):** almacena `expedientes.sqlite3`, `historia_del_expediente.md` y caché de páginas sueltas.

## Cómo ejecutarlo localmente (modo desarrollo)

### 1. Configurar motor de IA (opcional para búsqueda exacta)
Puedes configurar tu clave de Gemini o activar **Ollama local** directamente desde la pestaña **Configuración** en la interfaz, o copiando `back/.env.example` como `back/.env`:
- `GEMINI_API_KEY` (Google AI Studio)
- `OLLAMA_ENABLED=true` + `OLLAMA_MODEL=qwen3.5:4b` (local ilimitado en tu GPU)
- Opcionalmente `OPENROUTER_API_KEY`, `OPENAI_API_KEY` o `GROQ_API_KEY`.

### 2. Encender Backend (Terminal 1)
```powershell
back\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir back --reload --port 8000
```

### 3. Encender Frontend (Terminal 2)
```powershell
npm --prefix front run dev
```

Abre **`http://localhost:5173`** en tu navegador.

## Incorporar nuevos expedientes (ej. procesos de pertenencia)
Desde la interfaz, abre la pestaña **Configuración** → sección **«Incorporar otro expediente»**, indica el nombre, radicado opcional y selecciona la carpeta con **«Elegir carpeta...»**.

Luego:
1. En **Documentos**, pulsa **«Procesar expediente»** para extraer texto y ejecutar OCR en páginas escaneadas.
2. En **Cronología**, pulsa **«Analizar con IA»** para construir su línea de tiempo.
3. En **Consultas**, selecciona **«Cruzar todos los procesos»** en el selector de proceso.

*(También sigue disponible vía API en `POST /api/cases/import` desde `http://127.0.0.1:8000/docs`.)*

## Generar el instalador de Windows (`LawInspector_Setup.exe`)
Requiere Node.js, el entorno `back\.venv` (con PyInstaller) e Inno Setup 6:
```powershell
installer\build_installer.bat
```
El instalador quedará en `installer\output\LawInspector_Setup.exe` e instala la app en `%LOCALAPPDATA%\LawInspector` con datos locales en `%USERPROFILE%\LawInspector` (sin requerir permisos de administrador).

## Pruebas automatizadas y respaldo
- Correr toda la suite de pruebas (`10` tests):
  ```powershell
  back\.venv\Scripts\python.exe -m unittest discover -s back\tests -v
  ```
- Compilar frontend de producción:
  ```powershell
  npm --prefix front run build
  ```
- **Respaldo recomendado:** conserva una copia de `data/expedientes.sqlite3` para preservar todo el texto extraído, el OCR y la cronología sin tener que reprocesarlos.
