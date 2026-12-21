import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  FolderOpen,
  FolderPlus,
  KeyRound,
  Loader2,
  Save,
  Sparkles,
} from 'lucide-react';
import {
  fetchAppSettings,
  importCaseFolder,
  openLocalFolder,
  pickLocalFolder,
  saveCasePath,
  saveLlmSettings,
} from '../api/client.js';

export default function SettingsPage({ backendOnline, onSettingsChanged }) {
  const [settings, setSettings] = useState(null);
  const [loading, setLoading] = useState(true);
  const [feedback, setFeedback] = useState(null);

  // Estado formulario IA (nube principal + respaldos opcionales)
  const [geminiKey, setGeminiKey] = useState('');
  const [geminiModel, setGeminiModel] = useState('');
  const [geminiFallbacks, setGeminiFallbacks] = useState('');
  const [groqKey, setGroqKey] = useState('');
  const [openrouterKey, setOpenrouterKey] = useState('');
  const [openaiKey, setOpenaiKey] = useState('');
  const [ollamaEnabled, setOllamaEnabled] = useState(false);
  const [ollamaModel, setOllamaModel] = useState('qwen3.5:4b');
  const [savingLlm, setSavingLlm] = useState(false);

  // Estado edición rutas por caso
  const [casePaths, setCasePaths] = useState({});
  const [savingCaseId, setSavingCaseId] = useState(null);

  // Estado importar nuevo expediente
  const [newName, setNewName] = useState('');
  const [newRadicado, setNewRadicado] = useState('');
  const [newFolder, setNewFolder] = useState('');
  const [importing, setImporting] = useState(false);

  async function load() {
    if (!backendOnline) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const data = await fetchAppSettings();
      setSettings(data);
      setGeminiModel(data?.llm?.geminiModel || '');
      setGeminiFallbacks(data?.llm?.geminiFallbackModels || '');
      setOllamaEnabled(Boolean(data?.llm?.ollamaEnabled));
      setOllamaModel(data?.llm?.ollamaModel || 'qwen3.5:4b');
      const map = {};
      for (const c of data.cases || []) {
        map[c.id] = { rootPath: c.rootPath || '', radicado: c.radicado || '' };
      }
      setCasePaths(map);
    } catch (err) {
      setFeedback({ type: 'warn', text: err?.message || 'No se pudo cargar la configuración.' });
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, [backendOnline]);

  async function handleOpenFolder(path) {
    try {
      await openLocalFolder(path || null);
    } catch (err) {
      setFeedback({ type: 'warn', text: err?.message || 'No se pudo abrir la carpeta.' });
    }
  }

  async function handlePickForCase(caseId) {
    try {
      const res = await pickLocalFolder();
      if (res?.selected) {
        setCasePaths((prev) => ({
          ...prev,
          [caseId]: { ...(prev[caseId] || {}), rootPath: res.selected },
        }));
      }
    } catch (err) {
      setFeedback({ type: 'warn', text: err?.message || 'No se pudo abrir el selector.' });
    }
  }

  async function handleSaveCase(caseId) {
    const entry = casePaths[caseId];
    if (!entry?.rootPath?.trim()) return;
    setSavingCaseId(caseId);
    setFeedback(null);
    try {
      const updated = await saveCasePath({
        caseId,
        rootPath: entry.rootPath.trim(),
        radicado: entry.radicado?.trim() || '',
      });
      setSettings(updated);
      setFeedback({ type: 'ok', text: 'Ubicación del expediente actualizada correctamente.' });
      if (onSettingsChanged) onSettingsChanged();
    } catch (err) {
      setFeedback({ type: 'warn', text: err?.message || 'Error guardando la carpeta.' });
    } finally {
      setSavingCaseId(null);
    }
  }

  async function handleSaveLlm(e) {
    e.preventDefault();
    setSavingLlm(true);
    setFeedback(null);
    try {
      const payload = {
        geminiFallbackModels: geminiFallbacks.trim(),
        ollamaEnabled,
        ollamaModel: ollamaModel.trim() || 'qwen3.5:4b',
      };
      if (geminiKey.trim()) payload.geminiApiKey = geminiKey.trim();
      if (geminiModel.trim()) payload.geminiModel = geminiModel.trim();
      if (groqKey.trim()) payload.groqApiKey = groqKey.trim();
      if (openrouterKey.trim()) payload.openrouterApiKey = openrouterKey.trim();
      if (openaiKey.trim()) payload.openaiApiKey = openaiKey.trim();
      const updated = await saveLlmSettings(payload);
      setSettings(updated);
      setGeminiKey('');
      setGroqKey('');
      setOpenrouterKey('');
      setOpenaiKey('');
      setGeminiModel(updated?.llm?.geminiModel || '');
      setGeminiFallbacks(updated?.llm?.geminiFallbackModels || '');
      setOllamaEnabled(Boolean(updated?.llm?.ollamaEnabled));
      setOllamaModel(updated?.llm?.ollamaModel || 'qwen3.5:4b');
      setFeedback({
        type: 'ok',
        text: 'Configuración del asistente de IA guardada y activa.',
      });
      if (onSettingsChanged) onSettingsChanged();
    } catch (err) {
      setFeedback({ type: 'warn', text: err?.message || 'No se pudo guardar la configuración de IA.' });
    } finally {
      setSavingLlm(false);
    }
  }

  async function handlePickForImport() {
    try {
      const res = await pickLocalFolder();
      if (res?.selected) setNewFolder(res.selected);
    } catch (err) {
      setFeedback({ type: 'warn', text: err?.message || 'No se pudo abrir el selector.' });
    }
  }

  async function handleImportCase(e) {
    e.preventDefault();
    if (!newName.trim() || !newFolder.trim()) return;
    setImporting(true);
    setFeedback(null);
    try {
      const res = await importCaseFolder({
        name: newName.trim(),
        radicado: newRadicado.trim() || null,
        rootPath: newFolder.trim(),
        scanNow: true,
      });
      setNewName('');
      setNewRadicado('');
      setNewFolder('');
      await load();
      setFeedback({
        type: 'ok',
        text: 'Nuevo expediente importado e inventariado. Ve a «Documentos» y pulsa «Procesar expediente» para leer sus PDFs.',
      });
      if (onSettingsChanged) onSettingsChanged(res?.case?.id || null);
    } catch (err) {
      setFeedback({ type: 'warn', text: err?.message || 'No se pudo importar el expediente.' });
    } finally {
      setImporting(false);
    }
  }

  if (!backendOnline) {
    return (
      <div className="settings-layout">
        <div className="banner banner--warn">
          <AlertTriangle size={16} aria-hidden="true" />
          <span>Conecta el servidor local de LawInspector para administrar la configuración.</span>
        </div>
      </div>
    );
  }

  return (
    <div className="settings-layout">
      <div className="page-header">
        <div>
          <h1 className="page-title">Configuración y carpetas</h1>
          <p className="page-subtitle">
            Administra dónde están guardados los PDFs originales, la clave del asistente de IA y la
            incorporación de nuevos expedientes.
          </p>
        </div>
        {settings?.defaultSourceDir ? (
          <div className="page-header__actions">
            <button
              type="button"
              className="btn-primary"
              onClick={() => handleOpenFolder(settings.defaultSourceDir)}
            >
              <FolderOpen size={15} aria-hidden="true" />
              Abrir carpeta de expedientes
            </button>
          </div>
        ) : null}
      </div>

      {feedback ? (
        <div className={`banner ${feedback.type === 'ok' ? 'banner--info' : 'banner--warn'}`} role="status">
          {feedback.type === 'ok' ? (
            <CheckCircle2 size={16} aria-hidden="true" />
          ) : (
            <AlertTriangle size={16} aria-hidden="true" />
          )}
          <span>{feedback.text}</span>
        </div>
      ) : null}

      {loading ? (
        <div className="banner banner--neutral">
          <Loader2 size={16} className="spin" aria-hidden="true" />
          <span>Cargando configuración...</span>
        </div>
      ) : (
        <div className="settings-grid">
          <section className="settings-card">
            <div className="settings-card__head">
              <h2>
                <FolderOpen size={17} aria-hidden="true" /> Ubicación de los PDFs originales
              </h2>
              <p>
                Para ver la hoja original con «Abrir original», copia tus carpetas del expediente
                (<code>01PrimeraInstancia</code>, <code>02SegundaInstancia</code>,{' '}
                <code>03ControlesLegalidad</code>) en la carpeta por defecto o selecciona dónde las
                guardaste. No es necesario copiar los videos <code>.mp4</code>.
              </p>
            </div>

            {(settings?.cases || []).map((c) => {
              const edit = casePaths[c.id] || { rootPath: c.rootPath, radicado: c.radicado || '' };
              return (
                <div key={c.id} className="settings-case-box">
                  <div className="settings-case-box__top">
                    <strong>{c.name}</strong>
                    <span className={`pill ${c.filesReachable ? 'pill--ok' : 'pill--warn'}`}>
                      {c.filesReachable ? (
                        <>
                          <CheckCircle2 size={12} aria-hidden="true" /> PDFs conectados
                        </>
                      ) : (
                        <>
                          <AlertTriangle size={12} aria-hidden="true" /> Falta ubicar los PDFs
                        </>
                      )}
                    </span>
                  </div>

                  <label className="settings-field">
                    <span>Carpeta de los documentos</span>
                    <div className="settings-input-row">
                      <input
                        type="text"
                        value={edit.rootPath}
                        onChange={(e) =>
                          setCasePaths((prev) => ({
                            ...prev,
                            [c.id]: { ...edit, rootPath: e.target.value },
                          }))
                        }
                      />
                      <button
                        type="button"
                        className="btn-ghost"
                        onClick={() => handlePickForCase(c.id)}
                      >
                        Elegir carpeta...
                      </button>
                      <button
                        type="button"
                        className="btn-ghost"
                        onClick={() => handleOpenFolder(edit.rootPath)}
                      >
                        Abrir
                      </button>
                    </div>
                  </label>

                  <label className="settings-field">
                    <span>Radicado (opcional)</span>
                    <div className="settings-input-row">
                      <input
                        type="text"
                        placeholder="Ej. 00000-2024-00001-00"
                        value={edit.radicado}
                        onChange={(e) =>
                          setCasePaths((prev) => ({
                            ...prev,
                            [c.id]: { ...edit, radicado: e.target.value },
                          }))
                        }
                      />
                      <button
                        type="button"
                        className="btn-primary"
                        disabled={savingCaseId === c.id}
                        onClick={() => handleSaveCase(c.id)}
                      >
                        <Save size={14} aria-hidden="true" />
                        {savingCaseId === c.id ? 'Guardando...' : 'Guardar'}
                      </button>
                    </div>
                  </label>
                </div>
              );
            })}
          </section>

          <section className="settings-card">
            <div className="settings-card__head">
              <h2>
                <KeyRound size={17} aria-hidden="true" /> Asistente de IA (en la nube)
              </h2>
              <p>
                La <strong>Búsqueda exacta</strong> y la <strong>Cronología</strong> funcionan sin
                internet. Para el chat <strong>Asistente</strong>, solo necesitas una clave de{' '}
                <strong>Google AI Studio (Gemini)</strong> (sin instalar modelos locales). Si hay
                picos de demanda, el sistema cambia automáticamente entre los modelos de respaldo.
              </p>
            </div>

            <div className="settings-status-line">
              <Sparkles size={15} aria-hidden="true" />
              <span>
                Estado:{' '}
                <strong>
                  {settings?.llm?.hasGeminiKey
                    ? `Gemini activo (${settings.llm.geminiKeyMasked}) · ${settings?.llm?.targets?.length || 1} modelo(s) en cadena`
                    : settings?.llm?.configured
                      ? `Motor configurado (${settings?.llm?.targets?.map((t) => t.provider).join(', ')})`
                      : 'Sin clave de IA configurada'}
                </strong>
              </span>
            </div>

            <form className="settings-form" onSubmit={handleSaveLlm}>
              <label className="settings-field">
                <span>Clave GEMINI_API_KEY (opcional si ya está configurada)</span>
                <input
                  type="password"
                  placeholder="Pega aquí tu clave de Google AI Studio (AIza...)"
                  value={geminiKey}
                  onChange={(e) => setGeminiKey(e.target.value)}
                />
              </label>

              <label className="settings-field">
                <span>Modelo principal de Gemini</span>
                <input
                  type="text"
                  placeholder="Ej. gemini-3.5-flash-lite"
                  value={geminiModel}
                  onChange={(e) => setGeminiModel(e.target.value)}
                />
              </label>

              <label className="settings-field">
                <span>Modelos Gemini de respaldo automático (separados por coma)</span>
                <input
                  type="text"
                  placeholder="gemini-3-flash-preview,gemini-flash-lite-latest,gemini-3.8-flash"
                  value={geminiFallbacks}
                  onChange={(e) => setGeminiFallbacks(e.target.value)}
                />
              </label>

              <details className="settings-case-box">
                <summary style={{ cursor: 'pointer', fontSize: '0.84rem', fontWeight: 600 }}>
                  Respaldos opcionales en la nube (Groq / OpenRouter / OpenAI)
                </summary>
                <div className="settings-form" style={{ marginTop: '0.75rem' }}>
                  <label className="settings-field">
                    <span>
                      GROQ_API_KEY {settings?.llm?.hasGroqKey ? `(${settings.llm.groqKeyMasked})` : '(opcional, tier gratuito rápido)'}
                    </span>
                    <input
                      type="password"
                      placeholder="gsk_..."
                      value={groqKey}
                      onChange={(e) => setGroqKey(e.target.value)}
                    />
                  </label>
                  <label className="settings-field">
                    <span>
                      OPENROUTER_API_KEY {settings?.llm?.hasOpenrouterKey ? `(${settings.llm.openrouterKeyMasked})` : '(opcional)'}
                    </span>
                    <input
                      type="password"
                      placeholder="sk-or-..."
                      value={openrouterKey}
                      onChange={(e) => setOpenrouterKey(e.target.value)}
                    />
                  </label>
                  <label className="settings-field">
                    <span>
                      OPENAI_API_KEY {settings?.llm?.hasOpenaiKey ? `(${settings.llm.openaiKeyMasked})` : '(opcional)'}
                    </span>
                    <input
                      type="password"
                      placeholder="sk-..."
                      value={openaiKey}
                      onChange={(e) => setOpenaiKey(e.target.value)}
                    />
                  </label>

                  <label className="strict-toggle" style={{ width: 'fit-content' }}>
                    <input
                      type="checkbox"
                      checked={ollamaEnabled}
                      onChange={(e) => setOllamaEnabled(e.target.checked)}
                    />
                    <span>Avanzado: activar Ollama local (solo si tienes GPU y Ollama instalado)</span>
                  </label>

                  {ollamaEnabled ? (
                    <label className="settings-field">
                      <span>Modelo de Ollama</span>
                      <input
                        type="text"
                        placeholder="Ej. qwen3.5:4b"
                        value={ollamaModel}
                        onChange={(e) => setOllamaModel(e.target.value)}
                      />
                    </label>
                  ) : null}
                </div>
              </details>

              <div>
                <button
                  type="submit"
                  className="btn-primary"
                  disabled={savingLlm}
                >
                  <Save size={14} aria-hidden="true" />
                  {savingLlm ? 'Guardando...' : 'Guardar configuración de IA'}
                </button>
              </div>
            </form>
          </section>

          <section className="settings-card">
            <div className="settings-card__head">
              <h2>
                <FolderPlus size={17} aria-hidden="true" /> Incorporar otro expediente (ej. pertenencia)
              </h2>
              <p>
                Agrega una carpeta adicional para cruzarla con el proceso actual en Consultas
                conservando el radicado de cada fuente.
              </p>
            </div>

            <form className="settings-form" onSubmit={handleImportCase}>
              <label className="settings-field">
                <span>Nombre del expediente</span>
                <input
                  type="text"
                  placeholder="Ej. Proceso de Pertenencia"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                />
              </label>

              <label className="settings-field">
                <span>Radicado (opcional)</span>
                <input
                  type="text"
                  placeholder="Ej. 00000-2024-00002-00"
                  value={newRadicado}
                  onChange={(e) => setNewRadicado(e.target.value)}
                />
              </label>

              <label className="settings-field">
                <span>Carpeta con los documentos</span>
                <div className="settings-input-row">
                  <input
                    type="text"
                    placeholder="Selecciona la carpeta en tu equipo..."
                    value={newFolder}
                    onChange={(e) => setNewFolder(e.target.value)}
                  />
                  <button type="button" className="btn-ghost" onClick={handlePickForImport}>
                    Elegir carpeta...
                  </button>
                </div>
              </label>

              <div>
                <button
                  type="submit"
                  className="btn-primary"
                  disabled={importing || !newName.trim() || !newFolder.trim()}
                >
                  {importing ? (
                    <Loader2 size={15} className="spin" aria-hidden="true" />
                  ) : (
                    <FolderPlus size={15} aria-hidden="true" />
                  )}
                  {importing ? 'Importando...' : 'Importar y escanear carpeta'}
                </button>
              </div>
            </form>
          </section>
        </div>
      )}
    </div>
  );
}
