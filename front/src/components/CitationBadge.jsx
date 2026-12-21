import { useId, useRef } from 'react';
import { CheckCircle2, ExternalLink, FileText, Film, ShieldAlert } from 'lucide-react';

export default function CitationBadge({ citation, marker, onOpenOriginal, isActive }) {
  const reactId = useId();
  const popoverId = `cit-pop-${reactId.replace(/:/g, '')}`;
  const popoverRef = useRef(null);

  if (!citation) {
    return <span className="citation-chip citation-chip--missing">[{marker}]</span>;
  }

  const locationLabel =
    citation.fileType === 'video'
      ? `${citation.timestampStart}–${citation.timestampEnd}`
      : `página ${citation.page} · líneas ${citation.lineStart}–${citation.lineEnd}`;

  function handleDoubleClick(event) {
    event.preventDefault();
    if (popoverRef.current && typeof popoverRef.current.hidePopover === 'function') {
      try {
        popoverRef.current.hidePopover();
      } catch {
        // Ignorar si ya está cerrado
      }
    }
    onOpenOriginal(citation);
  }

  function handleOpenFromPopover() {
    if (popoverRef.current && typeof popoverRef.current.hidePopover === 'function') {
      try {
        popoverRef.current.hidePopover();
      } catch {
        // Ignorar si ya está cerrado
      }
    }
    onOpenOriginal(citation);
  }

  return (
    <span className="citation-inline">
      <button
        type="button"
        className={`citation-chip ${isActive ? 'citation-chip--active' : ''}`}
        popoverTarget={popoverId}
        onDoubleClick={handleDoubleClick}
        title="1 clic: vista previa · Doble clic: abrir original en el visor lateral"
        aria-label={`Ver cita ${marker}: ${citation.relativePath}, ${locationLabel}`}
      >
        [{marker}]
      </button>

      <div
        id={popoverId}
        ref={popoverRef}
        popover="auto"
        className="citation-popover anchored-overlay"
      >
        <div className="citation-popover__header">
          <span className="citation-popover__marker">[{marker}]</span>
          <span className="citation-popover__file" title={citation.relativePath}>
            {citation.fileType === 'video' ? (
              <Film size={14} aria-hidden="true" />
            ) : (
              <FileText size={14} aria-hidden="true" />
            )}
            <span>
              {citation.caseName ? `${citation.caseName} · ` : ''}
              {citation.relativePath}
            </span>
          </span>
        </div>

        <div className="citation-popover__meta">
          <span>{locationLabel}</span>
          {citation.folio ? <span>{citation.folio}</span> : null}
          <span>transcripción {citation.transcriptionVersion}</span>
        </div>

        <blockquote className="citation-popover__quote">«{citation.quote}»</blockquote>

        <div className="citation-popover__speaker">
          <strong>Voz / rol:</strong> {citation.speaker} · <em>{citation.sourceRole}</em>
        </div>

        <div className="citation-popover__footer">
          <span
            className={`verify-pill ${citation.verified ? 'verify-pill--ok' : 'verify-pill--warn'}`}
          >
            {citation.verified ? (
              <>
                <CheckCircle2 size={13} aria-hidden="true" /> Tramo verificado
              </>
            ) : (
              <>
                <ShieldAlert size={13} aria-hidden="true" /> Pendiente de verificación
              </>
            )}
          </span>

          <button
            type="button"
            className="btn-primary btn-sm"
            onClick={handleOpenFromPopover}
          >
            <ExternalLink size={13} aria-hidden="true" />
            Abrir original
          </button>
        </div>
      </div>
    </span>
  );
}
