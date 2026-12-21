const API_BASE = '/api';

async function requestJson(path, options = {}) {
  const { timeoutMs = 30000, signal: externalSignal, ...fetchOptions } = options;
  const controller = new AbortController();
  let timedOut = false;

  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener('abort', onExternalAbort, { once: true });
    }
  }

  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      headers: {
        'Content-Type': 'application/json',
        ...(fetchOptions.headers || {}),
      },
      signal: controller.signal,
      ...fetchOptions,
    });
  } catch (err) {
    if (err?.name === 'AbortError') {
      if (timedOut) {
        throw new Error(
          `Tiempo de espera agotado (${Math.round(timeoutMs / 1000)}s). Revisa la terminal de FastAPI para ver el detalle.`
        );
      }
      const cancelled = new Error('Consulta cancelada por el usuario.');
      cancelled.isCancelled = true;
      throw cancelled;
    }
    if (err instanceof TypeError || /failed to fetch/i.test(String(err?.message || ''))) {
      throw new Error(
        'No se pudo conectar con el servidor local de LawInspector. Verifica que la ventana «LawInspector está activo» siga abierta.'
      );
    }
    throw err;
  } finally {
    clearTimeout(timer);
    if (externalSignal) {
      externalSignal.removeEventListener('abort', onExternalAbort);
    }
  }

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const errBody = await response.json();
      if (errBody?.detail) detail = errBody.detail;
    } catch {
      // mantener HTTP status
    }
    throw new Error(detail);
  }
  return response.json();
}

export async function checkBackendHealth() {
  try {
    const data = await requestJson('/health');
    return { online: true, data };
  } catch {
    return { online: false, data: null };
  }
}

export async function fetchCases() {
  return requestJson('/cases');
}

export async function importCaseFolder(payload) {
  return requestJson('/cases/import', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function fetchInventory(caseId = 'extincion-dominio-01') {
  return requestJson(`/inventory?case_id=${encodeURIComponent(caseId)}`);
}

export async function triggerInventoryScan(payload = {}) {
  return requestJson('/inventory/scan', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function extractPilotDocuments(payload = {}) {
  return requestJson('/documents/extract-pilot', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function extractLocationDocument(locationId, force = false) {
  return requestJson(
    `/documents/${encodeURIComponent(locationId)}/extract?force=${force ? 'true' : 'false'}`,
    { method: 'POST' }
  );
}

export async function fetchPageTranscription(locationId, page) {
  return requestJson(
    `/documents/${encodeURIComponent(locationId)}/pages/${encodeURIComponent(page)}/transcription`
  );
}

export async function searchExpedienteLiteral({
  q,
  scope = 'all',
  caseId = 'extincion-dominio-01',
  limit = 8,
}) {
  const params = new URLSearchParams({ q, scope, case_id: caseId, limit: String(limit) });
  return requestJson(`/search?${params.toString()}`);
}

export async function createVerifiedCitation(payload) {
  return requestJson('/citations', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function resolveCitation(citationId) {
  return requestJson(`/citations/${encodeURIComponent(citationId)}`);
}

export async function fetchChatStatus(caseId = 'extincion-dominio-01') {
  return requestJson(`/chat/status?case_id=${encodeURIComponent(caseId)}`);
}

export async function askExpedienteAI({
  question,
  scope = 'all',
  strictMode = false,
  provider = 'auto',
  caseId = 'extincion-dominio-01',
  signal,
}) {
  return requestJson('/chat/ask', {
    method: 'POST',
    timeoutMs: strictMode ? 300000 : 240000,
    signal,
    body: JSON.stringify({ question, scope, strictMode, provider, caseId }),
  });
}

export async function fetchTimeline(caseId = 'extincion-dominio-01') {
  return requestJson(`/timeline?case_id=${encodeURIComponent(caseId)}`);
}

export async function seedPilotTimeline(caseId = 'extincion-dominio-01') {
  return requestJson(`/timeline/seed-pilot?case_id=${encodeURIComponent(caseId)}`, {
    method: 'POST',
  });
}

export async function rebuildTimeline(caseId = 'extincion-dominio-01') {
  return requestJson(`/timeline/rebuild?case_id=${encodeURIComponent(caseId)}`, {
    method: 'POST',
  });
}

export async function fetchTimelineMarkdown(caseId = 'extincion-dominio-01') {
  return requestJson(`/timeline/markdown?case_id=${encodeURIComponent(caseId)}`);
}

export async function fetchJobsStatus(caseId = 'extincion-dominio-01') {
  return requestJson(`/jobs?case_id=${encodeURIComponent(caseId)}`);
}

export async function startFullPipelineJob(caseId = 'extincion-dominio-01') {
  return requestJson(`/jobs/process-all?case_id=${encodeURIComponent(caseId)}`, {
    method: 'POST',
  });
}

export async function startExtractAllJob(caseId = 'extincion-dominio-01') {
  return requestJson(`/jobs/extract-all?case_id=${encodeURIComponent(caseId)}`, {
    method: 'POST',
  });
}

export async function startOcrBatchJob({ caseId = 'extincion-dominio-01', cuaderno = null, maxPages = 25 } = {}) {
  return requestJson('/jobs/ocr', {
    method: 'POST',
    body: JSON.stringify({ caseId, cuaderno, maxPages }),
  });
}

export async function startAiAnalysisJob({
  caseId = 'extincion-dominio-01',
  preset = 'phase1',
  cuaderno = null,
  sectionSize = 8,
  pageStrategy = 'smart',
  provider = 'auto',
  paceSeconds = 2.5,
  force = false,
} = {}) {
  return requestJson('/jobs/analyze', {
    method: 'POST',
    body: JSON.stringify({ caseId, preset, cuaderno, sectionSize, pageStrategy, provider, paceSeconds, force }),
  });
}

export async function pauseBackgroundJob(jobId) {
  return requestJson(`/jobs/${encodeURIComponent(jobId)}/pause`, {
    method: 'POST',
  });
}

export async function runSinglePageOcr(locationId, page) {
  return requestJson(
    `/documents/${encodeURIComponent(locationId)}/pages/${encodeURIComponent(page)}/ocr`,
    { method: 'POST', timeoutMs: 60000 }
  );
}

export function getOriginalPageUrl(documentId, page) {
  return `${API_BASE}/documents/${encodeURIComponent(documentId)}/pages/${page}`;
}

export async function fetchAppSettings() {
  return requestJson('/settings');
}

export async function saveLlmSettings(payload) {
  return requestJson('/settings/llm', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function saveCasePath(payload) {
  return requestJson('/settings/case-path', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function openLocalFolder(path = null) {
  return requestJson('/settings/open-folder', {
    method: 'POST',
    body: JSON.stringify({ path }),
  });
}

export async function pickLocalFolder() {
  return requestJson('/settings/pick-folder', {
    method: 'POST',
    timeoutMs: 120000,
  });
}
