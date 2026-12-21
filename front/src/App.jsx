import { useEffect, useRef, useState } from 'react';
import {
  FolderKanban,
  History,
  MessageSquareText,
  Scale,
  Settings,
  Wifi,
  WifiOff,
} from 'lucide-react';
import {
  askExpedienteAI,
  checkBackendHealth,
  createVerifiedCitation,
  extractLocationDocument,
  fetchCases,
  fetchChatStatus,
  fetchInventory,
  fetchJobsStatus,
  fetchPageTranscription,
  fetchTimeline,
  fetchTimelineMarkdown,
  pauseBackgroundJob,
  rebuildTimeline,
  runSinglePageOcr,
  searchExpedienteLiteral,
  seedPilotTimeline,
  startAiAnalysisJob,
  startFullPipelineJob,
} from './api/client.js';
import DocumentViewer from './components/DocumentViewer.jsx';
import {
  CASE_META,
  INITIAL_MESSAGES,
  MOCK_CITATIONS,
  MOCK_INVENTORY,
  MOCK_TIMELINE,
} from './data/mockExpediente.js';
import ChatPage from './pages/ChatPage.jsx';
import InventoryPage from './pages/InventoryPage.jsx';
import SettingsPage from './pages/SettingsPage.jsx';
import TimelinePage from './pages/TimelinePage.jsx';

const NAV_ITEMS = [
  { id: 'chat', label: 'Consultas', icon: MessageSquareText },
  { id: 'inventory', label: 'Documentos', icon: FolderKanban },
  { id: 'timeline', label: 'Cronología', icon: History },
  { id: 'settings', label: 'Configuración', icon: Settings },
];

export default function App() {
  const [activeView, setActiveView] = useState('chat');
  const [backendOnline, setBackendOnline] = useState(false);
  const [cases, setCases] = useState([]);
  const [activeCaseId, setActiveCaseId] = useState('extincion-dominio-01');
  const [chatStatus, setChatStatus] = useState(null);
  const [chatMode, setChatMode] = useState('literal');
  const [strictMode, setStrictMode] = useState(false);
  const [selectedProvider, setSelectedProvider] = useState('auto');
  const [messages, setMessages] = useState(INITIAL_MESSAGES);
  const [citationsMap, setCitationsMap] = useState(MOCK_CITATIONS);
  const [inventoryItems, setInventoryItems] = useState(MOCK_INVENTORY);
  const [inventorySummary, setInventorySummary] = useState(CASE_META.coverage);
  const [inventoryDuplicates, setInventoryDuplicates] = useState([]);
  const [isLoadingPage, setIsLoadingPage] = useState(false);
  const [isRunningPageOcr, setIsRunningPageOcr] = useState(false);
  const [isUpdatingTimeline, setIsUpdatingTimeline] = useState(false);
  const [jobsData, setJobsData] = useState(null);
  const [timelineEvents, setTimelineEvents] = useState(MOCK_TIMELINE);
  const [timelineCoverage, setTimelineCoverage] = useState(null);
  const [timelineLastByStage, setTimelineLastByStage] = useState([]);
  const [timelineMarkdown, setTimelineMarkdown] = useState('');
  const [activeCitation, setActiveCitation] = useState(null);
  const [isSending, setIsSending] = useState(false);
  const [actionError, setActionError] = useState('');
  const activeRequestAbortRef = useRef(null);

  const singleCaseId =
    activeCaseId === 'ALL' ? cases[0]?.id || 'extincion-dominio-01' : activeCaseId;
  const activeCaseObj = cases.find((c) => c.id === activeCaseId) || null;
  const activeCaseLabel =
    activeCaseId === 'ALL'
      ? `Todos los procesos (${cases.length})`
      : activeCaseObj?.name || CASE_META.name;

  function applyInventoryPayload(data) {
    if (!data) return;
    if (Array.isArray(data.items)) {
      setInventoryItems(data.items);
    }
    if (data.summary) {
      setInventorySummary(data.summary);
    }
    if (Array.isArray(data.duplicates)) {
      setInventoryDuplicates(data.duplicates);
    }
  }

  function applyTimelinePayload(data) {
    if (!data) return;
    if (Array.isArray(data.events)) {
      setTimelineEvents(data.events);
    }
    if (data.citations) {
      setCitationsMap((prev) => ({ ...prev, ...data.citations }));
    }
    if (data.coverage) {
      setTimelineCoverage(data.coverage);
    }
    if (Array.isArray(data.lastByStage)) {
      setTimelineLastByStage(data.lastByStage);
    }
    if (typeof data.markdownPreview === 'string') {
      setTimelineMarkdown(data.markdownPreview);
    }
  }

  useEffect(() => {
    let mounted = true;
    const targetCaseId = activeCaseId === 'ALL' ? 'extincion-dominio-01' : activeCaseId;
    setTimelineMarkdown('');
    setActionError('');
    checkBackendHealth().then(({ online }) => {
      if (!mounted) return;
      setBackendOnline(online);
      if (online) {
        fetchCases()
          .then((res) => {
            if (mounted && Array.isArray(res?.cases)) setCases(res.cases);
          })
          .catch(() => {});
        fetchChatStatus(targetCaseId)
          .then((status) => {
            if (!mounted) return;
            setChatStatus(status);
            if (status?.configured) {
              setChatMode('ai');
            }
          })
          .catch(() => {});
        fetchInventory(targetCaseId)
          .then((data) => {
            if (mounted) applyInventoryPayload(data);
          })
          .catch(() => {});
        fetchTimeline(targetCaseId)
          .then((data) => {
            if (mounted) applyTimelinePayload(data);
          })
          .catch(() => {});
        fetchJobsStatus(targetCaseId)
          .then((data) => {
            if (mounted) setJobsData(data);
          })
          .catch(() => {});
      }
    });
    return () => {
      mounted = false;
    };
  }, [activeCaseId]);

  const hasRunningJob = Boolean(jobsData?.jobs?.some((j) => j.status === 'running'));

  useEffect(() => {
    if (!backendOnline || !hasRunningJob) return undefined;
    const timer = setInterval(() => {
      fetchJobsStatus(singleCaseId)
        .then((data) => {
          setJobsData(data);
          if (!data?.jobs?.some((j) => j.status === 'running')) {
            fetchCases()
              .then((r) => Array.isArray(r?.cases) && setCases(r.cases))
              .catch(() => {});
            fetchInventory(singleCaseId).then(applyInventoryPayload).catch(() => {});
            fetchChatStatus(singleCaseId).then(setChatStatus).catch(() => {});
            fetchTimeline(singleCaseId).then(applyTimelinePayload).catch(() => {});
          }
        })
        .catch(() => {});
    }, 2500);
    return () => clearInterval(timer);
  }, [backendOnline, hasRunningJob, singleCaseId]);

  async function handleSendQuestion({
    question,
    scope,
    mode = chatMode,
    strictMode: useStrict = strictMode,
    provider = selectedProvider,
  }) {
    const scopeLabels = {
      all: 'Todo el expediente',
      '01PrimeraInstancia': '01 Primera Instancia',
      '02SegundaInstancia': '02 Segunda Instancia (C08)',
      '03ControlesLegalidad': '03 Controles de Legalidad',
    };

    const userMsg = {
      id: `user-${Date.now()}`,
      role: 'user',
      text: question,
      scopeLabel: scopeLabels[scope] || scope,
      strictMode: mode === 'ai' && useStrict,
    };

    setMessages((prev) => [...prev, userMsg]);
    setIsSending(true);
    const controller = new AbortController();
    activeRequestAbortRef.current = controller;

    try {
      if (backendOnline && mode === 'ai') {
        const res = await askExpedienteAI({
          question,
          scope,
          strictMode: useStrict,
          provider,
          caseId: activeCaseId,
          signal: controller.signal,
        });
        if (res?.citations) {
          setCitationsMap((prev) => ({ ...prev, ...res.citations }));
        }
        setMessages((prev) => [
          ...prev,
          {
            id: `assistant-${Date.now()}`,
            role: 'assistant',
            createdAt: res.strictMode
              ? 'Respuesta con doble verificación'
              : res.queryMode === 'overview'
                ? 'Vista panorámica con respaldo documental'
                : 'Respuesta con respaldo documental',
            queryMode: res.queryMode || 'focused',
            segments: res.segments || [{ text: 'Sin respuesta.' }],
            coverageNote: res.coverageNote,
            verification: res.verification,
          },
        ]);
      } else if (backendOnline) {
        const res = await searchExpedienteLiteral({
          q: question,
          scope,
          caseId: activeCaseId,
          limit: 6,
        });
        const matches = res?.matches || [];
        if (matches.length === 0) {
          setMessages((prev) => [
            ...prev,
            {
              id: `assistant-${Date.now()}`,
              role: 'assistant',
              createdAt: 'Búsqueda literal FTS5 (0 coincidencias)',
              segments: [
                {
                  text: `No encontré coincidencias literales para «${question}» en las piezas ya extraídas dentro del alcance seleccionado.`,
                },
              ],
              coverageNote:
                'Asegúrate de haber ejecutado «Procesar expediente» en la pestaña Documentos o amplía el alcance. Los documentos aún pendientes de OCR no aparecen en búsqueda literal hasta ser transcritos.',
            },
          ]);
        } else {
          const createdCitations = await Promise.all(
            matches.map((m) =>
              createVerifiedCitation({
                locationId: m.locationId,
                page: m.page,
                lineStart: m.lineStart,
                lineEnd: m.lineEnd,
                versionId: m.versionId,
                quotedText: m.matchedLine,
                sourceRole:
                  m.fileType === 'video'
                    ? 'Transcripción automática .srt (verificar audio)'
                    : 'Coincidencia literal FTS5 verificada',
              })
            )
          );

          const nextMap = {};
          const segments = [
            {
              text: `Encontré ${matches.length} coincidencia${matches.length === 1 ? '' : 's'} literal${matches.length === 1 ? '' : 'es'} para «${question}» en los documentos extraídos:\n`,
            },
          ];

          createdCitations.forEach((cit, idx) => {
            nextMap[cit.id] = cit;
            const marker = idx + 1;
            const loc =
              cit.fileType === 'video'
                ? `${cit.timestampStart || 'SRT'} · L${cit.lineStart}–${cit.lineEnd}`
                : `p. ${cit.page} · L${cit.lineStart}–${cit.lineEnd}`;
            const fileName = cit.relativePath.split('/').pop();
            segments.push({
              text: `\n• ${fileName} (${loc}): «${cit.quote}» `,
            });
            segments.push({ citationId: cit.id, marker });
          });

          setCitationsMap((prev) => ({ ...prev, ...nextMap }));
          setMessages((prev) => [
            ...prev,
            {
              id: `assistant-${Date.now()}`,
              role: 'assistant',
              createdAt: 'Búsqueda literal verificada (SQLite FTS5)',
              segments,
              coverageNote:
                'Resultado determinista sin IA (Hito 2). Cada [n] abre la vista previa literal y el doble clic carga la página real del PDF junto a sus líneas numeradas.',
            },
          ]);
        }
      } else {
        await new Promise((resolve) => setTimeout(resolve, 350));
        const lower = question.toLowerCase();
        const prefersC08 = lower.includes('tribunal') || lower.includes('c08') || lower.includes('apelac');
        const prefersProperty =
          lower.includes('matrícula') ||
          lower.includes('matricula') ||
          lower.includes('linderos') ||
          lower.includes('porción') ||
          lower.includes('inmueble');

        const segments = prefersC08
          ? [
              {
                text: 'En la vista previa de `C08TribunalApelacionSentencia` consta el auto que avoca conocimiento del recurso de apelación ',
              },
              { citationId: 'cit-c08-01', marker: 1 },
              {
                text: ' y el último archivo registrado corresponde a la trazabilidad del requerimiento al apoderado judicial ',
              },
              { citationId: 'cit-c08-18', marker: 2 },
              {
                text: '. Cuando conectemos el backend sobre los PDFs reales se verificará si existe providencia de fondo.',
              },
            ]
          : prefersProperty
            ? [
                {
                  text: 'Sobre el predio se identifican referencias a planos de división parcelaria en los anexos digitales ',
                },
                { citationId: 'cit-c04-planos', marker: 1 },
                {
                  text: ', alegaciones de posesión sobre porción delimitada ',
                },
                { citationId: 'cit-sent-01', marker: 2 },
                {
                  text: ' y menciones testimoniales sobre el lindero sur en declaración virtual ',
                },
                { citationId: 'cit-c02-video', marker: 3 },
                {
                  text: '. La comparación exacta de matrícula, áreas y linderos exigirá extraer los pasajes completos en el Hito 2.',
                },
              ]
            : [
                {
                  text: 'Aún estoy en modo vista previa sin backend FastAPI conectado. Como demostración del formato de respuesta auditable, aquí puedes inspeccionar la diferencia entre una petición de la defensa ',
                },
                { citationId: 'cit-sent-01', marker: 1 },
                { text: ' y la decisión resolutiva del juzgado ' },
                { citationId: 'cit-sent-02', marker: 2 },
                { text: '.' },
              ];

        setMessages((prev) => [
          ...prev,
          {
            id: `assistant-${Date.now()}`,
            role: 'assistant',
            createdAt: 'Simulación local (sin LLM aún)',
            segments,
            coverageNote:
              'Respuesta de prueba de interfaz. Conecta back/ (FastAPI + SQLite + FTS5) para consultar el texto real del expediente.',
          },
        ]);
      }
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: 'assistant',
          createdAt: err?.isCancelled ? 'Consulta cancelada' : 'Error en la consulta',
          segments: [
            {
              text:
                err?.message ||
                'No se pudo completar la consulta contra FastAPI. Verifica que el servidor local esté corriendo en http://127.0.0.1:8000.',
            },
          ],
        },
      ]);
    } finally {
      activeRequestAbortRef.current = null;
      setIsSending(false);
    }
  }

  function handleCancelQuestion() {
    if (activeRequestAbortRef.current) {
      activeRequestAbortRef.current.abort();
    }
  }

  async function handleSeedPilotTimeline() {
    if (!backendOnline || isUpdatingTimeline) return;
    setIsUpdatingTimeline(true);
    setActionError('');
    try {
      const data = await seedPilotTimeline(singleCaseId);
      applyTimelinePayload(data);
    } catch (err) {
      setActionError(err?.message || 'No se pudo inicializar la cronología piloto.');
    } finally {
      setIsUpdatingTimeline(false);
    }
  }

  async function handleRebuildTimeline() {
    if (!backendOnline || isUpdatingTimeline) return;
    setIsUpdatingTimeline(true);
    setActionError('');
    try {
      const data = await rebuildTimeline(singleCaseId);
      applyTimelinePayload(data);
    } catch (err) {
      setActionError(err?.message || 'No se pudo reconstruir la cronología.');
    } finally {
      setIsUpdatingTimeline(false);
    }
  }

  async function handleLoadTimelineMarkdown() {
    if (!backendOnline) return;
    try {
      const data = await fetchTimelineMarkdown(singleCaseId);
      if (data?.content) setTimelineMarkdown(data.content);
    } catch (err) {
      setActionError(err?.message || 'No se pudo cargar el documento resumen de la cronología.');
    }
  }

  async function handleStartFullPipeline() {
    if (!backendOnline) return;
    setActionError('');
    try {
      await startFullPipelineJob(singleCaseId);
      const data = await fetchJobsStatus(singleCaseId);
      setJobsData(data);
    } catch (err) {
      setActionError(err?.message || 'No se pudo iniciar el procesamiento del expediente.');
    }
  }

  async function handleStartPhase1Analysis(targetScope = 'phase1') {
    if (!backendOnline) return;
    setActionError('');
    const isPreset = targetScope === 'phase1' || targetScope === 'all';
    try {
      await startAiAnalysisJob({
        caseId: singleCaseId,
        preset: isPreset ? targetScope : 'all',
        cuaderno: isPreset ? null : targetScope,
        sectionSize: 8,
        pageStrategy: 'smart',
        provider: selectedProvider,
      });
      const data = await fetchJobsStatus(singleCaseId);
      setJobsData(data);
    } catch (err) {
      setActionError(err?.message || 'No se pudo iniciar el análisis IA de cronología.');
    }
  }

  async function handlePauseJob(jobId) {
    if (!backendOnline) return;
    setActionError('');
    try {
      await pauseBackgroundJob(jobId);
      const data = await fetchJobsStatus(singleCaseId);
      setJobsData(data);
    } catch (err) {
      setActionError(err?.message || 'No se pudo pausar el proceso en curso.');
    }
  }

  async function handleOcrViewerPage() {
    if (!backendOnline || !activeCitation?.locationId || isRunningPageOcr) return;
    setIsRunningPageOcr(true);
    try {
      await runSinglePageOcr(activeCitation.locationId, activeCitation.page);
      const trans = await fetchPageTranscription(activeCitation.locationId, activeCitation.page);
      setActiveCitation((prev) =>
        prev
          ? {
              ...prev,
              folio: trans.folio || prev.folio,
              transcriptionVersion: trans.activeVersion || prev.transcriptionVersion,
              sourceRole:
                trans.status === 'ocr_done'
                  ? 'Texto reconocido automáticamente'
                  : 'Hoja sin texto legible',
              pageLines: trans.lines || [],
            }
          : null
      );
      fetchJobsStatus(singleCaseId).then(setJobsData).catch(() => {});
      fetchChatStatus(singleCaseId).then(setChatStatus).catch(() => {});
      fetchInventory(singleCaseId).then(applyInventoryPayload).catch(() => {});
    } catch {
      // silencioso
    } finally {
      setIsRunningPageOcr(false);
    }
  }

  async function handleOpenInventoryItem(item) {
    if (!backendOnline) return;
    const rawId = Number(String(item.id).replace(/^loc-/, ''));
    if (!Number.isFinite(rawId)) return;

    setIsLoadingPage(true);
    try {
      let trans = await fetchPageTranscription(rawId, 1);
      if (trans.status === 'not_extracted') {
        await extractLocationDocument(rawId);
        trans = await fetchPageTranscription(rawId, 1);
      }

      setActiveCitation({
        id: `doc-view-${rawId}-p1`,
        documentId: String(rawId),
        locationId: rawId,
        relativePath: item.relativePath || item.name,
        fileType: item.extension === '.srt' ? 'video' : 'pdf',
        page: 1,
        totalPages: trans.totalPages || item.pageCount || 1,
        folio: trans.folio,
        lineStart: 1,
        lineEnd: Math.min(3, (trans.lines || []).length || 1),
        transcriptionVersion: trans.activeVersion || 'v1',
        verified: true,
        speaker: 'Documento abierto desde Inventario',
        sourceRole:
          trans.status === 'pending_ocr'
            ? 'Página escaneada pendiente de OCR'
            : 'Transcripción fija extraída',
        quote: trans.lines?.[0]?.text || 'Sin texto extraído en esta página.',
        pageLines: trans.lines || [],
      });
    } catch {
      // Ignorar fallo transitorio
    } finally {
      setIsLoadingPage(false);
    }
  }

  async function handleChangeViewerPage(nextPage) {
    if (!backendOnline || !activeCitation?.locationId || isLoadingPage) return;
    setIsLoadingPage(true);
    try {
      const trans = await fetchPageTranscription(activeCitation.locationId, nextPage);
      setActiveCitation((prev) =>
        prev
          ? {
              ...prev,
              page: nextPage,
              totalPages: trans.totalPages || prev.totalPages,
              folio: trans.folio,
              lineStart: 0,
              lineEnd: 0,
              transcriptionVersion: trans.activeVersion || prev.transcriptionVersion,
              sourceRole:
                trans.status === 'pending_ocr'
                  ? 'Página escaneada pendiente de OCR'
                  : 'Lectura directa de página',
              pageLines: trans.lines || [],
            }
          : null
      );
    } catch {
      // Ignorar fallo transitorio
    } finally {
      setIsLoadingPage(false);
    }
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar__brand">
          <span className="brand-mark" aria-hidden="true">
            <Scale size={18} />
          </span>
          <div>
            <span className="brand-name">LawInspector</span>
            <span className="brand-case">{activeCaseLabel}</span>
          </div>
        </div>

        <nav className="topbar__nav" aria-label="Vistas principales">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              className={`nav-btn ${activeView === id ? 'nav-btn--active' : ''}`}
              aria-current={activeView === id ? 'page' : undefined}
              onClick={() => {
                setActionError('');
                setActiveView(id);
              }}
            >
              <Icon size={15} aria-hidden="true" />
              <span>{label}</span>
            </button>
          ))}
        </nav>

        <div className="topbar__status">
          <span className={`conn-pill ${backendOnline ? 'conn-pill--online' : 'conn-pill--preview'}`}>
            {backendOnline ? (
              <>
                <Wifi size={13} aria-hidden="true" /> Sistema listo
              </>
            ) : (
              <>
                <WifiOff size={13} aria-hidden="true" /> Modo demostración
              </>
            )}
          </span>
        </div>
      </header>

      <div className={`workspace-grid ${activeCitation ? 'workspace-grid--split' : ''}`}>
        <main className="main-pane">
          {activeView === 'chat' ? (
            <ChatPage
              messages={messages}
              citationsMap={citationsMap}
              activeCitationId={activeCitation?.id}
              onOpenOriginal={setActiveCitation}
              onSendQuestion={handleSendQuestion}
              onCancelQuestion={handleCancelQuestion}
              isSending={isSending}
              backendOnline={backendOnline}
              chatStatus={chatStatus}
              chatMode={chatMode}
              onChangeChatMode={setChatMode}
              strictMode={strictMode}
              onToggleStrictMode={setStrictMode}
              selectedProvider={selectedProvider}
              onChangeProvider={setSelectedProvider}
              cases={cases}
              activeCaseId={activeCaseId}
              onChangeActiveCaseId={setActiveCaseId}
              onOpenSettings={() => setActiveView('settings')}
            />
          ) : null}

          {activeView === 'inventory' ? (
            <InventoryPage
              items={inventoryItems}
              coverage={inventorySummary}
              duplicates={inventoryDuplicates}
              jobsData={jobsData}
              cases={cases}
              activeCaseId={singleCaseId}
              onChangeActiveCaseId={setActiveCaseId}
              actionError={actionError}
              backendOnline={backendOnline}
              onStartFullPipeline={handleStartFullPipeline}
              onPauseJob={handlePauseJob}
              onOpenDocument={handleOpenInventoryItem}
            />
          ) : null}

          {activeView === 'timeline' ? (
            <TimelinePage
              events={timelineEvents}
              coverage={timelineCoverage}
              lastByStage={timelineLastByStage}
              markdownContent={timelineMarkdown}
              citationsMap={citationsMap}
              activeCitationId={activeCitation?.id}
              inventoryItems={inventoryItems}
              cases={cases}
              activeCaseId={singleCaseId}
              onChangeActiveCaseId={setActiveCaseId}
              actionError={actionError}
              backendOnline={backendOnline}
              isUpdating={isUpdatingTimeline}
              jobsData={jobsData}
              onStartPhase1Analysis={handleStartPhase1Analysis}
              onPauseJob={handlePauseJob}
              onSeedPilot={handleSeedPilotTimeline}
              onRebuild={handleRebuildTimeline}
              onLoadMarkdown={handleLoadTimelineMarkdown}
              onOpenOriginal={setActiveCitation}
            />
          ) : null}

          {activeView === 'settings' ? (
            <SettingsPage
              backendOnline={backendOnline}
              onSettingsChanged={(importedCaseId) => {
                const nextCaseId = importedCaseId || singleCaseId;
                if (importedCaseId) {
                  setActiveCaseId(importedCaseId);
                }
                fetchCases().then((r) => Array.isArray(r?.cases) && setCases(r.cases)).catch(() => {});
                fetchChatStatus(nextCaseId)
                  .then((s) => {
                    setChatStatus(s);
                    if (s?.configured) setChatMode('ai');
                  })
                  .catch(() => {});
                fetchInventory(nextCaseId).then(applyInventoryPayload).catch(() => {});
                fetchTimeline(nextCaseId).then(applyTimelinePayload).catch(() => {});
                fetchJobsStatus(nextCaseId).then(setJobsData).catch(() => {});
              }}
            />
          ) : null}
        </main>

        {activeCitation ? (
          <DocumentViewer
            citation={activeCitation}
            backendOnline={backendOnline}
            isLoadingPage={isLoadingPage}
            isRunningOcr={isRunningPageOcr}
            onChangePage={handleChangeViewerPage}
            onRunPageOcr={handleOcrViewerPage}
            onClose={() => setActiveCitation(null)}
          />
        ) : null}
      </div>
    </div>
  );
}
