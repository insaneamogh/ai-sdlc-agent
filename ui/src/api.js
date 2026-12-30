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
    if (response.status === 401 && !path.startsWith('/auth/') && path !== '/me/password') {
      window.dispatchEvent(new Event('signed-out'));
    }
    const detail = data?.detail;
    const message = Array.isArray(detail) ? detail.map((d) => d.msg).join('. ') : detail;
    const error = new Error(message || `The API answered with status ${response.status}`);
    throw Object.assign(error, { status: response.status });
  }
  return data;
}

const send = (method) => (path, body) => request(path, { method, body: JSON.stringify(body ?? {}) });
const post = send('POST');
const put = send('PUT');
const id = encodeURIComponent;

export const authOptions = () => request('/auth/options');
export const signUp = (body) => post('/auth/signup', body);
export const logIn = (body) => post('/auth/login', body);
export const logOut = () => post('/auth/logout');
export const changePassword = (body) => post('/me/password', body);

// All of these answer with the updated user.
export const getMe = () => request('/me');
export const connectProvider = (provider, body) => put(`/providers/${id(provider)}`, body);
export const setDefaultProvider = (provider) => put('/me/default-provider', { provider });
export const connectGitHub = (token) => put('/connections/github', { token });
export const connectHost = (host, body) => put(`/connections/git:${host}`, body);
export const connectJira = (body) => put('/connections/jira', body);
export const connectClickUp = (token) => put('/connections/clickup', { token });
export const connectMcp = (body) => put('/mcp', body);
export const disconnect = (name) => request(`/connections/${id(name)}`, { method: 'DELETE' });

export const listProviders = () => request('/providers');
export const listModels = (provider, body) => post(`/providers/${id(provider)}/models`, body);

export const listMcpPresets = () => request('/mcp/presets');
export const listMcpTools = (body) => post('/mcp/tools', body);

export const resolveInput = (input) => post('/resolve', { input });
export const openWork = () => request('/work');
export const listRepositories = () => request('/repositories'); // [{ name, private, branch }]
export const listBranches = (repo) => request(`/repositories/branches?repo=${id(repo)}`);
export const fixFindings = (runId, ids) => post(`/runs/${id(runId)}/fix`, { ids });
export const postReview = (runId, ids) => post(`/runs/${id(runId)}/post-review`, { ids });
export const listRuns = () => request('/runs?limit=20');
export const getRun = (runId) => request(`/runs/${id(runId)}`);
export const getTrace = (runId) => request(`/runs/${id(runId)}/trace`);
export const getSpan = (runId, spanId) => request(`/runs/${id(runId)}/trace/${spanId}`);
export const startRun = (body) => post('/runs', body);
export const cancelRun = (runId) => post(`/runs/${id(runId)}/cancel`);
export const resumeRun = (runId) => post('/workflow/resume', { thread_id: runId });
export const createPullRequest = (runId) => post(`/runs/${id(runId)}/pull-request`);
export const approveRun = (runId) => post(`/runs/${id(runId)}/approve`);
export const replyToRun = (runId, message) => post(`/runs/${id(runId)}/reply`, { message });
export const getFeedback = (runId) => request(`/runs/${id(runId)}/pull-request/feedback`);
export const addressFeedback = (runId, ids) => post(`/runs/${id(runId)}/pull-request/address`, { ids });
export const patchUrl = (runId) => `${BASE}/runs/${id(runId)}/patch`;

const EVENTS = ['workflow_start', 'node_start', 'node_complete', 'node_error', 'workflow_complete', 'workflow_error'];

/**
 * Load a run and its trace, and keep both up to date until the run ends. Returns a stop function.
 * Model and tool calls arrive with their event. Any other event only signals that the run changed.
 */
export function followRun(runId, onRun, onSpans, onError) {
  const spans = new Map();
  let source = null;
  let stopped = false;
  let loading = false;
  let stale = false;

  const add = (found) => {
    found.forEach((span) => spans.set(span.id, span));
    onSpans([...spans.values()].sort((a, b) => a.id - b.id));
  };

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
          source?.close();
          const trace = await getTrace(runId);
          if (!stopped) add(trace);
          stop();
        } else if (!source) {
          source = new EventSource(`${BASE}/runs/${id(runId)}/events`);
          EVENTS.forEach((name) => source.addEventListener(name, load));
          source.addEventListener('span', (event) => add([JSON.parse(event.data).span]));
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
