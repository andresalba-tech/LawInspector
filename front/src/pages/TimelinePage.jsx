import { useMemo, useState } from 'react';
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  Clock,
  FileCode2,
  Loader2,
  Pause,
  RefreshCw,
  Sparkles,
} from 'lucide-react';
import CitationBadge from '../components/CitationBadge.jsx';

function CertaintyBadge({ certainty }) {
  if (certainty === 'confirmada') {
    return (
      <span className="pill pill--ok">
        <CheckCircle2 size={12} aria-hidden="true" /> Fecha confirmada
      </span>
    );
  }
  if (certainty === 'incierta') {
    return (
      <span className="pill pill--warn">
        <AlertTriangle size={12} aria-hidden="true" /> Fecha incierta
      </span>
    );
  }
  return (
    <span className="pill pill--neutral">
      <Clock size={12} aria-hidden="true" /> Pendiente de extracción
    </span>
  );
}

const DEFAULT_ANALYSIS_SCOPES = [
  { value: 'all', label: 'Todo el expediente (Fase 2)' },
  { value: 'phase1', label: 'Piezas clave (Fase 1)' },
  { value: 'C01Fiscalia', label: 'C01 Fiscalía' },
  { value: 'C02Juzgado', label: 'C02 Juzgado' },
  { value: 'C03CuadernosJuzgado', label: 'C03 Cuadernos Juzgado' },
  { value: "C04AnexosCD'sCuadernoNo3", label: 'C04 Anexos Cuaderno 3' },
  { value: "C05AnexosCD'sCuadernoNo4", label: 'C05 Anexos Cuaderno 4' },
  { value: 'C06ControlesLegalidad', label: 'C06 Controles Legalidad' },
  { value: 'C07ApelacionPruebas', label: 'C07 Apelación Pruebas' },
  { value: 'C08TribunalApelacionSentencia', label: 'C08 Tribunal Apelación' },
  { value: '03ControlesLegalidad', label: '03 Controles de Legalidad' },
];

export default function TimelinePage({
  events,
  coverage,
  lastByStage = [],
  markdownContent = '',
  citationsMap,
  activeCitationId,
  inventoryItems = [],
  cases = [],
  activeCaseId = 'extincion-dominio-01',
  onChangeActiveCaseId,
  actionError = '',
  backendOnline = false,
  isUpdating = false,
  jobsData = null,
  onStartPhase1Analysis,
  onPauseJob,
  onSeedPilot,
  onRebuild,
  onLoadMarkdown,
  onOpenOriginal,
}) {
  const [showMarkdown, setShowMarkdown] = useState(false);
  const [analysisScope, setAnalysisScope] = useState('all');

  const analysisScopes = useMemo(() => {
    const discovered = new Set();
    for (const item of inventoryItems || []) {
      const folder = String(item?.folder || '');
      const parts = folder.split('/').map((p) => p.trim()).filter(Boolean);
      const target = parts.length >= 2 ? parts[1] : parts[0];
      if (target) discovered.add(target);
    }
    if (discovered.size === 0) {
      return DEFAULT_ANALYSIS_SCOPES;
    }
    const knownLabels = new Map(DEFAULT_ANALYSIS_SCOPES.map((s) => [s.value, s.label]));
    const extras = Array.from(discovered)
      .sort((a, b) => a.localeCompare(b, 'es'))
      .map((val) => ({ value: val, label: knownLabels.get(val) || val }));
    return [
      { value: 'all', label: 'Todo el expediente (Fase 2)' },
      { value: 'phase1', label: 'Piezas clave (Fase 1)' },
      ...extras,
    ];
  }, [inventoryItems]);

  const effectiveScope = analysisScopes.some((s) => s.value === analysisScope)
    ? analysisScope
    : 'all';

  const activeAiJob = (jobsData?.jobs || []).find(
    (j) => j.jobType === 'ai_analysis' && j.status === 'running'
  );
  const lastAiJob = (jobsData?.jobs || []).find((j) => j.jobType === 'ai_analysis');

  function handleToggleMarkdown() {
    const next = !showMarkdown;
    setShowMarkdown(next);
    if (next && !markdownContent && onLoadMarkdown) {
      onLoadMarkdown();
    }
  }

  return (
    <div className="timeline-layout">
      <div className="page-header">
        <div>
          <h1 className="page-title">Cronología del caso</h1>
          <p className="page-subtitle">
            Resumen ordenado por fechas con acceso directo a cada documento original. Conserva
            fechas inciertas y avisa si dos documentos discrepan.
          </p>
        </div>

        <div className="page-header__actions">
          {backendOnline && cases.length > 1 && onChangeActiveCaseId ? (
            <label className="scope-selector">
              <span>Proceso</span>
              <select
                value={activeCaseId}
                onChange={(e) => onChangeActiveCaseId(e.target.value)}
              >
                {cases.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>
          ) : null}

          {backendOnline ? (
            <>
              <button
                type="button"
                className="btn-ghost"
                onClick={handleToggleMarkdown}
              >
                <FileCode2 size={15} aria-hidden="true" />
                {showMarkdown ? 'Ocultar resumen' : 'Ver documento resumen'}
              </button>

              {activeAiJob ? (
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => onPauseJob && onPauseJob(activeAiJob.id)}
                >
                  <Pause size={15} aria-hidden="true" />
                  Pausar análisis IA
                </button>
              ) : (
                <>
                  <select
                    className="scope-selector"
                    aria-label="Alcance del análisis IA"
                    value={effectiveScope}
                    onChange={(e) => setAnalysisScope(e.target.value)}
                  >
                    {analysisScopes.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="btn-primary"
                    onClick={() => onStartPhase1Analysis && onStartPhase1Analysis(effectiveScope)}
                    disabled={isUpdating}
                    title="Analizar con IA los documentos pendientes del alcance elegido (reanudable)"
                  >
                    <Sparkles size={15} aria-hidden="true" />
                    Analizar con IA
                  </button>
                </>
              )}

              <button
                type="button"
                className="btn-ghost"
                onClick={onRebuild || onSeedPilot}
                disabled={isUpdating}
                title="Reconstruir la línea de tiempo y historia_del_expediente.md desde SQLite"
              >
                {isUpdating ? (
                  <Loader2 size={15} className="spin" aria-hidden="true" />
                ) : (
                  <RefreshCw size={15} aria-hidden="true" />
                )}
                {isUpdating ? 'Actualizando...' : 'Refrescar'}
              </button>
            </>
          ) : null}
        </div>
      </div>

      {actionError ? (
        <div className="banner banner--warn" role="alert">
          <AlertTriangle size={16} aria-hidden="true" />
          <span>{actionError}</span>
        </div>
      ) : null}

      {activeAiJob ? (
        <section className="banner banner--info" role="status">
          <Loader2 size={16} className="spin" aria-hidden="true" />
          <span>
            <strong>Analista IA en progreso:</strong> {activeAiJob.currentItem || 'Procesando...'}{' '}
            ({activeAiJob.processedItems}/{activeAiJob.totalItems} documentos). El avance se guarda
            sección por sección.
          </span>
        </section>
      ) : lastAiJob?.summaryText ? (
        <section className="banner banner--neutral" role="status">
          <Sparkles size={16} aria-hidden="true" />
          <span>
            <strong>Último análisis IA:</strong> {lastAiJob.summaryText}
          </span>
        </section>
      ) : null}

      <section className="banner banner--neutral" aria-label="Cobertura actual de la cronología">
        <Calendar size={16} aria-hidden="true" />
        {coverage ? (
          <span>
            <strong>Cobertura real en SQLite:</strong> {coverage.totalTimelineEvents} actuaciones
            consolidadas provenientes de {coverage.documentsWithTimelineEvents} documentos (análisis
            IA completado: {coverage.aiCompletedDocs ?? 0}; PDFs inventariados: {coverage.totalPdfs}
            ; pendientes OCR: {coverage.pdfsNeedingOcr}).
            {coverage.discrepanciesCount > 0
              ? ` Discrepancias de fecha detectadas: ${coverage.discrepanciesCount}.`
              : ' Sin discrepancias de fecha detectadas en el conjunto actual.'}
          </span>
        ) : (
          <span>
            <strong>Cobertura actual (muestra piloto):</strong> conecta FastAPI y pulsa{' '}
            <em>Construir cronología piloto</em> para generar la historia real desde{' '}
            <code>121Sentencia.pdf</code> y <code>C08TribunalApelacionSentencia</code>.
          </span>
        )}
      </section>

      {showMarkdown ? (
        <section className="markdown-preview-box" aria-label="Vista previa de historia_del_expediente.md">
          <div className="viewer-section-label">
            <span>data/historia_del_expediente.md</span>
            <span className="mono">Generado desde SQLite</span>
          </div>
          <pre className="markdown-preview-pre">
            {markdownContent || 'Cargando historia_del_expediente.md...'}
          </pre>
        </section>
      ) : null}

      {lastByStage.length > 0 ? (
        <section className="stage-summary-grid" aria-label="Última actuación documentada por asunto">
          {lastByStage.map((item) => (
            <article key={item.stage} className="stage-summary-card">
              <span className="stage-summary-card__stage mono">{item.stage}</span>
              <strong className="stage-summary-card__title">{item.title}</strong>
              <span className="stage-summary-card__date">Última documentada: {item.dateLabel}</span>
            </article>
          ))}
        </section>
      ) : null}

      {events.length === 0 ? (
        <section className="banner banner--info" role="status">
          <Sparkles size={16} aria-hidden="true" />
          <span>
            Este expediente aún no tiene actuaciones en la cronología. Primero procesa sus PDFs en{' '}
            <strong>Documentos</strong> y luego pulsa <strong>Analizar con IA</strong> aquí arriba.
          </span>
        </section>
      ) : (
        <ol className="timeline-list">
          {events.map((event) => (
          <li key={event.id} className="timeline-item">
            <div className="timeline-item__rail" aria-hidden="true">
              <span className="timeline-dot" />
            </div>

            <article className="timeline-card">
              <div className="timeline-card__top">
                <span className="timeline-card__date">{event.dateLabel}</span>
                <div className="timeline-card__badges">
                  <CertaintyBadge certainty={event.dateCertainty} />
                  {typeof event.hasOriginalSource === 'boolean' ? (
                    <span
                      className={`pill ${event.hasOriginalSource ? 'pill--ok' : 'pill--neutral'}`}
                    >
                      {event.hasOriginalSource ? 'Documento original' : 'Mención en antecedentes'}
                    </span>
                  ) : null}
                  {event.hasDiscrepancy ? (
                    <span className="pill pill--warn">
                      <AlertTriangle size={12} aria-hidden="true" /> Discrepancia de fecha
                    </span>
                  ) : null}
                </div>
              </div>

              <div className="timeline-card__meta">
                <span className="mono">{event.stage}</span>
                <span>·</span>
                <span>{event.actor}</span>
                {event.actionType ? (
                  <>
                    <span>·</span>
                    <span>{event.actionType}</span>
                  </>
                ) : null}
              </div>

              <h2 className="timeline-card__title">{event.title}</h2>

              {event.hasDiscrepancy && event.discrepancyNote ? (
                <p className="timeline-card__discrepancy">{event.discrepancyNote}</p>
              ) : null}

              <p className="timeline-card__summary">
                {event.summary}{' '}
                {(event.citations || []).map((ref) => (
                  <CitationBadge
                    key={`${event.id}-${ref.citationId}`}
                    citation={citationsMap[ref.citationId]}
                    marker={ref.marker}
                    isActive={activeCitationId === ref.citationId}
                    onOpenOriginal={onOpenOriginal}
                  />
                ))}
              </p>
            </article>
          </li>
        ))}
        </ol>
      )}
    </div>
  );
}
