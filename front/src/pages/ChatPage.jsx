import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Info,
  Loader2,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
} from 'lucide-react';
import CitationBadge from '../components/CitationBadge.jsx';
import { SUGGESTED_QUESTIONS } from '../data/mockExpediente.js';

const EXACT_SUGGESTIONS = [
  'RESUELVE',
  'linderos',
  'matricula',
  'medidas cautelares',
  'avoca conocimiento',
];

const SCOPES = [
  { value: 'all', label: 'Todo el expediente' },
  { value: '01PrimeraInstancia', label: 'Primera Instancia' },
  { value: '02SegundaInstancia', label: 'Segunda Instancia (Tribunal)' },
  { value: '03ControlesLegalidad', label: 'Controles de Legalidad' },
];

export default function ChatPage({
  messages,
  citationsMap,
  activeCitationId,
  onOpenOriginal,
  onSendQuestion,
  onCancelQuestion,
  isSending,
  backendOnline,
  chatStatus,
  chatMode,
  onChangeChatMode,
  strictMode,
  onToggleStrictMode,
  selectedProvider = 'auto',
  onChangeProvider,
  cases = [],
  activeCaseId = 'extincion-dominio-01',
  onChangeActiveCaseId,
  onOpenSettings,
}) {
  const [question, setQuestion] = useState('');
  const [scope, setScope] = useState('all');
  const [elapsedSec, setElapsedSec] = useState(0);
  const loadingBubbleRef = useRef(null);

  useEffect(() => {
    if (!isSending) {
      setElapsedSec(0);
      return undefined;
    }
    setElapsedSec(0);
    loadingBubbleRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    const intervalId = setInterval(() => {
      setElapsedSec((prev) => prev + 1);
    }, 1000);
    return () => clearInterval(intervalId);
  }, [isSending]);

  const llmReady = Boolean(backendOnline && chatStatus?.configured);
  const usingAi = backendOnline && chatMode === 'ai';
  const configuredProviders = chatStatus?.providers || [];

  function handleSubmit(event) {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || isSending) return;
    onSendQuestion({
      question: trimmed,
      scope,
      mode: chatMode,
      strictMode,
      provider: selectedProvider,
    });
    setQuestion('');
  }

  return (
    <div className="chat-layout">
      <div className="page-header">
        <div>
          <h1 className="page-title">Consultas sobre el expediente</h1>
          <p className="page-subtitle">
            Cada afirmación incluye citas numeradas: <strong>1 clic</strong> muestra el pasaje
            literal; <strong>doble clic</strong> (o «Abrir original») abre la página real al lado.
          </p>
        </div>

        <div className="chat-controls">
          {backendOnline ? (
            <div className="mode-toggle" role="group" aria-label="Tipo de consulta">
              <button
                type="button"
                className={`mode-btn ${chatMode === 'ai' ? 'mode-btn--active' : ''}`}
                onClick={() => onChangeChatMode('ai')}
              >
                <Sparkles size={13} aria-hidden="true" />
                Asistente
              </button>
              <button
                type="button"
                className={`mode-btn ${chatMode === 'literal' ? 'mode-btn--active' : ''}`}
                onClick={() => onChangeChatMode('literal')}
              >
                <Search size={13} aria-hidden="true" />
                Búsqueda exacta
              </button>
            </div>
          ) : null}

          {usingAi ? (
            <label
              className="strict-toggle"
              title="Realiza una segunda revisión automática para confirmar quién habla y que el pasaje citado realmente sustente cada conclusión"
            >
              <input
                type="checkbox"
                checked={strictMode}
                onChange={(e) => onToggleStrictMode(e.target.checked)}
              />
              <ShieldCheck size={14} aria-hidden="true" />
              <span>Doble verificación</span>
            </label>
          ) : null}

          {backendOnline && cases.length > 1 && onChangeActiveCaseId ? (
            <label className="scope-selector">
              <span>Proceso</span>
              <select
                value={activeCaseId}
                onChange={(e) => onChangeActiveCaseId(e.target.value)}
              >
                <option value="ALL">Cruzar todos los procesos</option>
                {cases.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>
          ) : null}

          <label className="scope-selector">
            <span>Alcance</span>
            <select value={scope} onChange={(e) => setScope(e.target.value)}>
              {SCOPES.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>

          {usingAi && configuredProviders.length > 1 && onChangeProvider ? (
            <label className="scope-selector">
              <span>Motor</span>
              <select
                value={selectedProvider}
                onChange={(e) => onChangeProvider(e.target.value)}
              >
                <option value="auto">Automático</option>
                {configuredProviders.map((prov) => (
                  <option key={prov} value={prov}>
                    {prov === 'ollama'
                      ? 'Local (sin límites)'
                      : prov.charAt(0).toUpperCase() + prov.slice(1)}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>
      </div>

      {!backendOnline ? (
        <div className="banner banner--info" role="status">
          <Info size={16} aria-hidden="true" />
          <span>
            <strong>Modo demostración:</strong> el servidor local no está encendido. Puedes explorar
            cómo funcionan las citas <code>[1]</code>–<code>[6]</code> y el visor lateral con datos
            de muestra.
          </span>
        </div>
      ) : usingAi && !llmReady ? (
        <div className="banner banner--warn" role="status">
          <AlertTriangle size={16} aria-hidden="true" />
          <span>
            <strong>Falta configurar un motor de lectura:</strong> pega tu clave de Gemini o activa
            Ollama local en la pestaña{' '}
            {onOpenSettings ? (
              <button
                type="button"
                className="table-link-btn"
                onClick={onOpenSettings}
              >
                Configuración
              </button>
            ) : (
              <strong>Configuración</strong>
            )}
            . Mientras tanto puedes usar <strong>Búsqueda exacta</strong> arriba.
          </span>
        </div>
      ) : usingAi ? (
        <div className="banner banner--info" role="status">
          <Sparkles size={16} aria-hidden="true" />
          <span>
            <strong>Listo para consultar:</strong>{' '}
            {(chatStatus?.extractedPages ?? 0).toLocaleString('es-CO')} páginas analizadas con
            verificación automática de citas en el documento original
            {strictMode ? ' y doble verificación activa.' : '.'}
          </span>
        </div>
      ) : (
        <div className="banner banner--info" role="status">
          <Info size={16} aria-hidden="true" />
          <span>
            <strong>Búsqueda exacta de palabras:</strong> ideal para ubicar radicados, números de
            matrícula, apellidos o frases textuales y abrir directamente la página original.
          </span>
        </div>
      )}

      <div className="chat-thread">
        {messages.map((msg) => {
          if (msg.role === 'user') {
            return (
              <article key={msg.id} className="chat-bubble chat-bubble--user">
                <div className="chat-bubble__meta">
                  Consulta · {msg.scopeLabel || 'Todo el expediente'}
                  {msg.strictMode ? ' · Doble verificación' : ''}
                </div>
                <p>{msg.text}</p>
              </article>
            );
          }

          const citedIds = [];
          for (const seg of msg.segments || []) {
            if (seg.citationId && !citedIds.some((c) => c.citationId === seg.citationId)) {
              citedIds.push({ citationId: seg.citationId, marker: seg.marker });
            }
          }

          const ver = msg.verification;

          return (
            <article key={msg.id} className="chat-bubble chat-bubble--assistant">
              <div className="chat-bubble__meta">
                <Sparkles size={14} aria-hidden="true" />
                <span>{msg.createdAt}</span>
              </div>

              {ver ? (
                <div className="verification-bar">
                  <span
                    className={`pill ${
                      ver.layer1Checked > 0 && ver.layer1Verified === ver.layer1Checked
                        ? 'pill--ok'
                        : 'pill--warn'
                    }`}
                  >
                    <CheckCircle2 size={12} aria-hidden="true" />
                    Citas verificadas en original ({ver.layer1Verified}/{ver.layer1Checked})
                  </span>

                  {ver.layer2Ran ? (
                    <span
                      className={`pill ${ver.layer2Flagged === 0 ? 'pill--ok' : 'pill--warn'}`}
                    >
                      <ShieldCheck size={12} aria-hidden="true" />
                      {ver.layer2Flagged === 0
                        ? `Doble verificación aprobada (${ver.layer2Supported})`
                        : `Doble verificación: ${ver.layer2Supported} aprobadas · ${ver.layer2Flagged} por revisar`}
                    </span>
                  ) : null}
                </div>
              ) : null}

              <div className="chat-bubble__prose">
                {(msg.segments || []).map((seg, idx) => {
                  if (seg.citationId) {
                    return (
                      <CitationBadge
                        key={`${msg.id}-${seg.citationId}-${idx}`}
                        citation={citationsMap[seg.citationId]}
                        marker={seg.marker}
                        isActive={activeCitationId === seg.citationId}
                        onOpenOriginal={onOpenOriginal}
                      />
                    );
                  }
                  if (seg.warning) {
                    return (
                      <span key={`${msg.id}-warn-${idx}`} className="claim-warning">
                        <AlertTriangle size={13} aria-hidden="true" /> {seg.warning}
                      </span>
                    );
                  }
                  return <span key={`${msg.id}-txt-${idx}`}>{seg.text}</span>;
                })}
              </div>

              {msg.coverageNote ? (
                <p className="chat-bubble__coverage">
                  <strong>Cobertura y alcance:</strong> {msg.coverageNote}
                </p>
              ) : null}

              {citedIds.length > 0 ? (
                <div className="sources-strip">
                  <span className="sources-strip__label">
                    <BookOpen size={13} aria-hidden="true" /> Fuentes citadas:
                  </span>
                  <div className="sources-strip__list">
                    {citedIds.map(({ citationId, marker }) => {
                      const cit = citationsMap[citationId];
                      if (!cit) return null;
                      const fileName = cit.relativePath.split('/').pop();
                      const loc =
                        cit.fileType === 'video'
                          ? cit.timestampStart || 'Audiencia'
                          : `p. ${cit.page} · L${cit.lineStart}–${cit.lineEnd}`;
                      return (
                        <button
                          key={citationId}
                          type="button"
                          className={`source-card ${
                            activeCitationId === citationId ? 'source-card--active' : ''
                          }`}
                          onClick={() => onOpenOriginal(cit)}
                        >
                          <span className="source-card__num">[{marker}]</span>
                          <span className="source-card__info">
                            <strong title={cit.relativePath}>{fileName}</strong>
                            <small>
                              {cit.caseName && activeCaseId === 'ALL' ? `${cit.caseName} · ` : ''}
                              {loc}
                            </small>
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ) : null}
            </article>
          );
        })}

        {isSending ? (
          <article
            ref={loadingBubbleRef}
            className="chat-bubble chat-bubble--assistant chat-bubble--loading"
            role="status"
            aria-live="polite"
          >
            <div className="loading-row">
              <div className="loading-row__left">
                <Loader2 size={20} className="spin loading-spinner" aria-hidden="true" />
                <div>
                  <div className="loading-title">
                    {usingAi
                      ? strictMode
                        ? 'Analizando el expediente con doble verificación...'
                        : 'Analizando el expediente...'
                      : 'Buscando coincidencias exactas...'}
                    <span className="loading-timer mono">{elapsedSec}s</span>
                  </div>
                  <div className="loading-detail">
                    {usingAi
                      ? 'Localizando páginas relevantes, redactando la respuesta y comprobando cada cita en los originales.'
                      : 'Revisando las páginas y verificando los pasajes literales.'}
                  </div>
                </div>
              </div>

              {onCancelQuestion ? (
                <button
                  type="button"
                  className="btn-ghost btn-sm"
                  onClick={onCancelQuestion}
                >
                  <Square size={12} aria-hidden="true" />
                  Cancelar
                </button>
              ) : null}
            </div>
          </article>
        ) : null}
      </div>

      <section className="suggestions-bar" aria-label="Consultas sugeridas">
        {(usingAi || !backendOnline ? SUGGESTED_QUESTIONS : EXACT_SUGGESTIONS).map((item) => (
          <button
            key={item}
            type="button"
            className="suggestion-pill"
            onClick={() => setQuestion(item)}
          >
            {item}
          </button>
        ))}
      </section>

      <form className="chat-composer" onSubmit={handleSubmit}>
        <label htmlFor="chat-question-input" className="sr-only">
          Escribe una consulta sobre el expediente
        </label>
        <input
          id="chat-question-input"
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={
            usingAi
              ? 'Escribe tu pregunta sobre el expediente (actuaciones, decisiones, fechas, matrículas, linderos)...'
              : 'Buscar palabra o número exacto (ej. RESUELVE, linderos, matricula, "medidas cautelares")...'
          }
          disabled={isSending}
        />
        <button
          type="submit"
          className="btn-primary"
          disabled={isSending || !question.trim() || (usingAi && !llmReady)}
        >
          {isSending ? (
            <Loader2 size={15} className="spin" aria-hidden="true" />
          ) : (
            <Send size={15} aria-hidden="true" />
          )}
          {isSending
            ? `Procesando (${elapsedSec}s)...`
            : usingAi
              ? 'Consultar'
              : 'Buscar'}
        </button>
      </form>
    </div>
  );
}
