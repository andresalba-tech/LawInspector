import { useEffect, useRef, useState } from 'react';
import {
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Copy,
  FileText,
  Film,
  Layers,
  Loader2,
  ScanText,
  X,
} from 'lucide-react';
import { getOriginalPageUrl } from '../api/client.js';

export default function DocumentViewer({
  citation,
  backendOnline,
  onClose,
  onChangePage,
  onRunPageOcr,
  isLoadingPage = false,
  isRunningOcr = false,
}) {
  const [activeTab, setActiveTab] = useState('both');
  const [copied, setCopied] = useState(false);
  const firstHighlightedRef = useRef(null);

  useEffect(() => {
    setCopied(false);
    if (firstHighlightedRef.current) {
      firstHighlightedRef.current.scrollIntoView({
        behavior: 'smooth',
        block: 'center',
      });
    }
  }, [citation?.id]);

  if (!citation) return null;

  const isVideo = citation.fileType === 'video';
  const locationText = isVideo
    ? `Marca de tiempo ${citation.timestampStart}–${citation.timestampEnd}`
    : `Página ${citation.page}${citation.totalPages ? ` de ${citation.totalPages}` : ''} · Líneas ${citation.lineStart}–${citation.lineEnd}`;

  function handleCopyCitation() {
    const formatted = `${citation.relativePath} · ${locationText} · transcripción ${citation.transcriptionVersion}\n«${citation.quote}»`;
    navigator.clipboard?.writeText(formatted).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    });
  }

  return (
    <aside className="viewer-pane" aria-label="Visor lateral de fuente original">
      <header className="viewer-pane__header">
        <div className="viewer-pane__title-group">
          <div className="viewer-pane__badge-row">
            {citation.caseName ? (
              <span className="pill pill--neutral">{citation.caseName}</span>
            ) : null}
            <span className="pill pill--neutral">
              {isVideo ? <Film size={12} aria-hidden="true" /> : <FileText size={12} aria-hidden="true" />}
              {isVideo ? 'Audiencia (video)' : 'Documento PDF'}
            </span>
            <span className="pill pill--ok">
              <CheckCircle2 size={12} aria-hidden="true" />
              transcripción {citation.transcriptionVersion}
            </span>
          </div>
          <h2 className="viewer-pane__path" title={citation.relativePath}>
            {citation.relativePath}
          </h2>
          <p className="viewer-pane__submeta">
            {locationText}
            {citation.folio ? ` · ${citation.folio}` : ''}
          </p>
        </div>

        <div className="viewer-pane__actions">
          <button
            type="button"
            className="btn-ghost btn-sm"
            onClick={handleCopyCitation}
            title="Copiar referencia con cita literal"
          >
            {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
            {copied ? 'Copiada' : 'Copiar cita'}
          </button>
          <button
            type="button"
            className="btn-icon"
            onClick={onClose}
            aria-label="Cerrar visor lateral"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>
      </header>

      <div className="viewer-pane__context">
        <div>
          <strong>Quién habla / fuente:</strong> {citation.speaker}
        </div>
        <div>
          <strong>Naturaleza del pasaje:</strong> {citation.sourceRole}
        </div>
      </div>

        <div className="viewer-pane__tabs" role="tablist" aria-label="Modo de visualización">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'both'}
            className={`viewer-tab ${activeTab === 'both' ? 'viewer-tab--active' : ''}`}
            onClick={() => setActiveTab('both')}
          >
            <Layers size={14} aria-hidden="true" /> Original y transcripción
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'transcription'}
            className={`viewer-tab ${activeTab === 'transcription' ? 'viewer-tab--active' : ''}`}
            onClick={() => setActiveTab('transcription')}
          >
            Solo líneas fijas
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'original'}
            className={`viewer-tab ${activeTab === 'original' ? 'viewer-tab--active' : ''}`}
            onClick={() => setActiveTab('original')}
          >
            Solo original
          </button>

          {backendOnline && !isVideo && citation.totalPages > 1 && onChangePage ? (
            <div className="viewer-pager">
              <button
                type="button"
                className="btn-icon"
                disabled={isLoadingPage || citation.page <= 1}
                onClick={() => onChangePage(citation.page - 1)}
                aria-label="Página anterior"
                title="Página anterior"
              >
                <ChevronLeft size={16} aria-hidden="true" />
              </button>
              <span className="mono">
                {citation.page}/{citation.totalPages}
              </span>
              <button
                type="button"
                className="btn-icon"
                disabled={isLoadingPage || citation.page >= citation.totalPages}
                onClick={() => onChangePage(citation.page + 1)}
                aria-label="Página siguiente"
                title="Página siguiente"
              >
                <ChevronRight size={16} aria-hidden="true" />
              </button>
            </div>
          ) : null}
        </div>

      <div className="viewer-pane__body">
        {activeTab !== 'transcription' ? (
          <section className="viewer-original-box" aria-label="Vista de página original">
            <div className="viewer-section-label">
              <span>{isVideo ? 'Reproductor en marca exacta' : `Original — Página ${citation.page}`}</span>
              <span className="mono">{citation.folio || 'Sin folio'}</span>
            </div>

            {backendOnline ? (
              isVideo ? (
                <div className="viewer-original-placeholder">
                  <Film size={28} aria-hidden="true" />
                  <p>
                    El proxy liviano del video se reproducirá desde{' '}
                    <strong className="mono">{citation.timestampStart}</strong> al activar el
                    endpoint multimedia de FastAPI.
                  </p>
                </div>
              ) : (
                <iframe
                  title={`Página ${citation.page} de ${citation.relativePath}`}
                  src={getOriginalPageUrl(citation.documentId, citation.page)}
                  className="viewer-pdf-frame"
                />
              )
            ) : (
              <div className="viewer-original-placeholder">
                {isVideo ? <Film size={26} aria-hidden="true" /> : <FileText size={26} aria-hidden="true" />}
                <p>
                  <strong>Vista previa del original lista para FastAPI.</strong> Al conectar el
                  backend, aquí se renderizará únicamente{' '}
                  {isVideo ? (
                    <>
                      el tramo <span className="mono">{citation.timestampStart}</span> del video
                    </>
                  ) : (
                    <>
                      la <strong>página {citation.page}</strong> puntual del PDF (sin descargar
                      archivos completos de 300 MB)
                    </>
                  )}
                  .
                </p>
              </div>
            )}
          </section>
        ) : null}

        {activeTab !== 'original' ? (
          <section className="viewer-lines-box" aria-label="Transcripción con líneas numeradas fijas">
            <div className="viewer-section-label">
              <span>Transcripción fija ({citation.transcriptionVersion})</span>
              <span className="mono">
                {citation.lineStart > 0
                  ? `Líneas ${citation.lineStart}–${citation.lineEnd} resaltadas`
                  : `${(citation.pageLines || []).length} líneas`}
              </span>
            </div>

            {(citation.pageLines || []).length === 0 && backendOnline && !isVideo ? (
              <div className="viewer-original-placeholder">
                <ScanText size={24} aria-hidden="true" />
                <p>
                  Esta página es una hoja escaneada sin texto reconocido aún. Puedes leer su texto
                  automáticamente ahora sin alterar el documento original.
                </p>
                {onRunPageOcr ? (
                  <button
                    type="button"
                    className="btn-primary btn-sm"
                    onClick={onRunPageOcr}
                    disabled={isRunningOcr}
                  >
                    {isRunningOcr ? (
                      <Loader2 size={14} className="spin" aria-hidden="true" />
                    ) : (
                      <ScanText size={14} aria-hidden="true" />
                    )}
                    {isRunningOcr ? 'Leyendo página...' : 'Leer texto de esta página'}
                  </button>
                ) : null}
              </div>
            ) : (
              <ol className="transcription-lines">
                {(citation.pageLines || []).map((line) => {
                  const isHighlighted =
                    citation.lineStart > 0 &&
                    line.number >= citation.lineStart &&
                    line.number <= citation.lineEnd;
                  const isFirstHighlighted =
                    citation.lineStart > 0 && line.number === citation.lineStart;
                  return (
                    <li
                      key={line.number}
                      ref={isFirstHighlighted ? firstHighlightedRef : null}
                      className={`transcription-line ${
                        isHighlighted ? 'transcription-line--highlight' : ''
                      }`}
                    >
                      <span className="transcription-line__num">{line.number}</span>
                      <span className="transcription-line__text">{line.text}</span>
                    </li>
                  );
                })}
              </ol>
            )}
          </section>
        ) : null}
      </div>
    </aside>
  );
}
