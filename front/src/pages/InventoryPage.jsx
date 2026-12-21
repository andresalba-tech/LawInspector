import { useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  FileSpreadsheet,
  FileText,
  Film,
  FolderSearch,
  Loader2,
  Pause,
  RefreshCw,
  Search,
} from 'lucide-react';

export default function InventoryPage({
  items,
  coverage,
  duplicates = [],
  jobsData = null,
  cases = [],
  activeCaseId = 'extincion-dominio-01',
  onChangeActiveCaseId,
  actionError = '',
  backendOnline,
  onStartFullPipeline,
  onPauseJob,
  onOpenDocument,
}) {
  const [search, setSearch] = useState('');
  const [formatFilter, setFormatFilter] = useState('ALL');
  const [statusFilter, setStatusFilter] = useState('ALL');

  const formats = useMemo(
    () => ['ALL', ...Array.from(new Set(items.map((item) => item.format)))],
    [items]
  );

  const statuses = useMemo(
    () => ['ALL', ...Array.from(new Set(items.map((item) => item.status)))],
    [items]
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return items.filter((item) => {
      if (formatFilter !== 'ALL' && item.format !== formatFilter) return false;
      if (statusFilter !== 'ALL' && item.status !== statusFilter) return false;
      if (!q) return true;
      return (
        item.name.toLowerCase().includes(q) ||
        item.folder.toLowerCase().includes(q) ||
        item.note.toLowerCase().includes(q)
      );
    });
  }, [items, search, formatFilter, statusFilter]);

  function getStatusClass(status) {
    const lower = status.toLowerCase();
    if (lower.includes('listo')) return 'status-badge status-badge--ok';
    if (lower.includes('parcial') || lower.includes('vacía')) return 'status-badge status-badge--warn';
    return 'status-badge status-badge--pending';
  }

  const jobCov = jobsData?.coverage;
  const activeJob = jobsData?.jobs?.find((j) => j.status === 'running') || null;
  const lastJob = !activeJob ? jobsData?.jobs?.[0] || null : null;
  const readablePages = (jobCov?.extractedTextPages || 0) + (jobCov?.ocrDonePages || 0);
  const reviewedPages = readablePages + (jobCov?.illegiblePages || 0);
  const totalPdfPages = jobCov?.totalPdfPages || coverage?.totalPages || 0;
  const pendingPages = (jobCov?.pendingOcrPages || 0) + (jobCov?.notExtractedPages || 0);
  const coveragePct =
    totalPdfPages > 0 ? Math.min(100, Math.round((reviewedPages / totalPdfPages) * 100)) : 0;

  return (
    <div className="inventory-layout">
      <div className="page-header">
        <div>
          <h1 className="page-title">Documentos del expediente</h1>
          <p className="page-subtitle">
            Revisa qué archivos y cuadernos están cubiertos por las respuestas del asistente. Haz
            clic en cualquier PDF o transcripción para abrirlo en el visor lateral.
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

          {activeJob ? (
            <button
              type="button"
              className="btn-ghost"
              onClick={() => onPauseJob && onPauseJob(activeJob.id)}
            >
              <Pause size={15} aria-hidden="true" />
              Pausar procesamiento
            </button>
          ) : (
            <button
              type="button"
              className="btn-primary"
              onClick={onStartFullPipeline}
              disabled={!backendOnline}
              title="Revisa archivos nuevos, lee documentos y procesa cualquier página escaneada pendiente automáticamente"
            >
              <RefreshCw size={15} aria-hidden="true" />
              {pendingPages > 0 ? 'Procesar expediente' : 'Actualizar documentos'}
            </button>
          )}
        </div>
      </div>

      {actionError ? (
        <div className="banner banner--warn" role="alert">
          <AlertTriangle size={16} aria-hidden="true" />
          <span>{actionError}</span>
        </div>
      ) : null}

      {backendOnline && jobCov ? (
        <section className="coverage-panel" aria-label="Cobertura de lectura del expediente">
          <div className="coverage-panel__top">
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
              {pendingPages === 0 ? (
                <CheckCircle2 size={16} style={{ color: 'var(--ok-ink)' }} aria-hidden="true" />
              ) : null}
              <strong>
                {pendingPages === 0
                  ? 'Expediente completamente revisado (100%)'
                  : `Lectura del expediente: ${coveragePct}%`}
              </strong>
            </div>
            <div className="coverage-panel__meta mono">
              {readablePages.toLocaleString('es-CO')} págs legibles ·{' '}
              {jobCov.illegiblePages > 0
                ? `${jobCov.illegiblePages.toLocaleString('es-CO')} en blanco/sin texto · `
                : ''}
              {pendingPages > 0
                ? `${pendingPages.toLocaleString('es-CO')} pendientes`
                : '0 pendientes'}
            </div>
          </div>
          <div
            className="progress-track"
            role="progressbar"
            aria-valuenow={coveragePct}
            aria-valuemin={0}
            aria-valuemax={100}
          >
            <div className="progress-fill" style={{ width: `${coveragePct}%` }} />
          </div>

          {activeJob ? (
            <div className="job-status-row">
              <div className="job-status-row__left">
                <Loader2 size={16} className="spin loading-spinner" aria-hidden="true" />
                <span>
                  <strong>Procesando documentos:</strong> {activeJob.processedItems}/
                  {activeJob.totalItems} · <span className="mono">{activeJob.currentItem}</span>
                </span>
              </div>
            </div>
          ) : lastJob && lastJob.summaryText ? (
            <p className="job-last-summary">{lastJob.summaryText}</p>
          ) : null}
        </section>
      ) : null}

      <section className="kpi-grid" aria-label="Resumen de volumen del expediente">
        <article className="kpi-card">
          <div className="kpi-card__icon">
            <FileText size={18} aria-hidden="true" />
          </div>
          <div>
            <span className="kpi-card__value">{coverage.pdfs ?? 0}</span>
            <span className="kpi-card__label">
              {totalPdfPages
                ? `Documentos PDF (${totalPdfPages.toLocaleString('es-CO')} páginas)`
                : 'Documentos PDF'}
            </span>
          </div>
        </article>

        <article className="kpi-card">
          <div className="kpi-card__icon">
            <FolderSearch size={18} aria-hidden="true" />
          </div>
          <div>
            <span className="kpi-card__value">
              {jobCov ? readablePages.toLocaleString('es-CO') : coverage.textPages ?? 0}
            </span>
            <span className="kpi-card__label">Páginas legibles para consulta</span>
          </div>
        </article>

        <article className="kpi-card">
          <div className="kpi-card__icon">
            <Film size={18} aria-hidden="true" />
          </div>
          <div>
            <span className="kpi-card__value">
              {coverage.videos ?? 0} / {coverage.videosWithSrt ?? coverage.subtitles ?? 0}
            </span>
            <span className="kpi-card__label">Audiencias en video con transcripción</span>
          </div>
        </article>

        <article className="kpi-card">
          <div className="kpi-card__icon">
            <FileSpreadsheet size={18} aria-hidden="true" />
          </div>
          <div>
            <span className="kpi-card__value">{coverage.indicesXlsm ?? 0}</span>
            <span className="kpi-card__label">
              {coverage.xlsmTotalEntries
                ? `Índices judiciales (${coverage.xlsmTotalEntries} actuaciones)`
                : 'Índices judiciales (.xlsm)'}
            </span>
          </div>
        </article>
      </section>

      {duplicates.length > 0 ? (
        <div className="banner banner--neutral" role="status">
          <span>
            <strong>Documentos duplicados detectados:</strong> {duplicates.length} archivos
            idénticos aparecen repetidos en más de una carpeta ({coverage.duplicateLocations} copias
            adicionales). Se conservan todas sus ubicaciones sin duplicar hechos.
          </span>
        </div>
      ) : null}

      <div className="toolbar">
        <label className="search-input">
          <Search size={15} aria-hidden="true" />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Buscar por nombre de archivo, cuaderno u observación..."
            aria-label="Filtrar documentos"
          />
        </label>

        <div className="toolbar__filters">
          <label className="filter-select">
            <span>Formato</span>
            <select value={formatFilter} onChange={(e) => setFormatFilter(e.target.value)}>
              {formats.map((fmt) => (
                <option key={fmt} value={fmt}>
                  {fmt === 'ALL' ? 'Todos' : fmt}
                </option>
              ))}
            </select>
          </label>

          <label className="filter-select">
            <span>Estado</span>
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              {statuses.map((st) => (
                <option key={st} value={st}>
                  {st === 'ALL' ? 'Todos' : st}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>

      <div
        tabIndex={0}
        role="region"
        aria-labelledby="inventory-table-caption"
        className="table-wrapper"
      >
        <table className="inventory-table">
          <caption id="inventory-table-caption">
            Piezas registradas en el expediente ({filtered.length} mostradas)
          </caption>
          <thead>
            <tr>
              <th scope="col">Archivo</th>
              <th scope="col">Cuaderno / Carpeta</th>
              <th scope="col">Formato</th>
              <th scope="col">Tamaño</th>
              <th scope="col">Páginas / Cobertura</th>
              <th scope="col">Estado</th>
              <th scope="col">Observación</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((item) => {
              const canOpen =
                backendOnline &&
                onOpenDocument &&
                (item.extension === '.pdf' || item.extension === '.srt');
              return (
                <tr key={item.id}>
                  <th scope="row">
                    {canOpen ? (
                      <button
                        type="button"
                        className="table-link-btn"
                        onClick={() => onOpenDocument(item)}
                        title="Abrir original y transcripción en el visor lateral"
                      >
                        {item.name}
                      </button>
                    ) : (
                      item.name
                    )}
                  </th>
                  <td className="mono-cell">{item.folder}</td>
                  <td>{item.format}</td>
                  <td className="mono-cell">{item.sizeMB > 0 ? `${item.sizeMB.toFixed(2)} MB` : '—'}</td>
                  <td>{item.pages}</td>
                  <td>
                    <span className={getStatusClass(item.status)}>{item.status}</span>
                  </td>
                  <td>{item.note}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
