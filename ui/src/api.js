// The UI and API share an origin: Vite proxies /api in development, FastAPI serves both in production.
const BASE = import.meta.env.VITE_API_BASE || '/api/v1';

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(BASE + path, {
      ...options,
      headers: options.body ? { 'Content-Type': 'application/json' } : undefined,
    });
  } catch {
    throw new Error('Cannot reach the API. Is the backend running on port 8001?');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    const message = Array.isArray(detail) ? detail.map((d) => d.msg).join('. ') : detail;
    throw new Error(message || `The API answered with status ${response.status}`);
  }
  return data;
}

const post = (path, body) => request(path, { method: 'POST', body: JSON.stringify(body ?? {}) });
const id = encodeURIComponent;

export const getConfig = () => request('/config/check');
export const listRuns = () => request('/runs?limit=10');
export const getRun = (runId) => request(`/runs/${id(runId)}`);
export const startRun = (body) => post('/runs', body);
export const resumeRun = (runId) => post('/workflow/resume', { thread_id: runId });
export const createPullRequest = (runId) => post(`/runs/${id(runId)}/pull-request`);
export const patchUrl = (runId) => `${BASE}/runs/${id(runId)}/patch`;

const EVENTS = ['workflow_start', 'node_start', 'node_complete', 'node_error', 'workflow_complete', 'workflow_error'];

/**
 * Load a run and keep it up to date until it stops running. Returns a stop function.
 * Events only signal that something changed; the run itself is the source of truth.
 */
export function followRun(runId, onRun, onError) {
  let source = null;
  let stopped = false;
  let loading = false;
  let stale = false;

  const stop = () => {
    stopped = true;
    source?.close();
  };

  const load = async () => {
    if (loading) {
      stale = true;
      return;
    }
    loading = true;
    try {
      do {
        stale = false;
        const run = await getRun(runId);
        if (stopped) return;
        onRun(run);
        if (run.status !== 'running') {
          stop();
        } else if (!source) {
          source = new EventSource(`${BASE}/runs/${id(runId)}/events`);
          EVENTS.forEach((name) => source.addEventListener(name, load));
        }
      } while (stale && !stopped);
    } catch (error) {
      if (!stopped) onError(error);
    } finally {
      loading = false;
    }
  };

  load();
  return stop;
}
