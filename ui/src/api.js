// Every call uses the session cookie. Model keys are sent once, when saved, and never come back.
const BASE = '/api/v1';

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function call(method, path, body) {
  let res;
  try {
    res = await fetch(BASE + path, {
      method,
      credentials: 'same-origin',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError('Could not reach the server. Check that it is running.', 0);
  }
  const text = await res.text();
  let data = text;
  try { data = text ? JSON.parse(text) : null; } catch { /* plain text, such as a diff */ }
  if (!res.ok) {
    const detail = data?.detail;
    const message = Array.isArray(detail) ? detail.map((d) => `${d.loc?.at(-1)}: ${d.msg}`).join('. ') : detail;
    if (res.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event('signed-out'));
    throw new ApiError(message || (res.status >= 500 ? 'The server had a problem. Try again.' : `Request failed (${res.status})`), res.status);
  }
  return data;
}

const api = {
  me: () => call('GET', '/auth/me'),
  signup: (email, password) => call('POST', '/auth/signup', { email, password }),
  login: (email, password) => call('POST', '/auth/login', { email, password }),
  logout: () => call('POST', '/auth/logout'),
  providers: () => call('GET', '/providers').then((r) => r.providers),
  keys: () => call('GET', '/keys').then((r) => r.keys),
  addKey: (key) => call('POST', '/keys', key),
  changeKey: (id, change) => call('PATCH', `/keys/${id}`, change),
  removeKey: (id) => call('DELETE', `/keys/${id}`),
  models: (id) => call('GET', `/keys/${id}/models`).then((r) => r.models),
  capabilities: () => call('GET', '/capabilities'),
  runs: () => call('GET', '/runs').then((r) => r.runs),
  run: (id) => call('GET', `/runs/${id}`),
  startRun: (body) => call('POST', '/runs', body),
  deleteRun: (id) => call('DELETE', `/runs/${id}`),
  message: (id, text, mode) => call('POST', `/runs/${id}/messages`, { text, mode }),
  changeRun: (id, change) => call('PATCH', `/runs/${id}`, change),
  undo: (id) => call('POST', `/runs/${id}/undo`),
  approve: (id, approval, allowed, always = false) => call('POST', `/runs/${id}/approvals/${approval}`, { allowed, always }),
  cancel: (id) => call('POST', `/runs/${id}/cancel`),
  diff: (id) => call('GET', `/runs/${id}/diff`),
  trace: (id) => call('GET', `/runs/${id}/trace`).then((r) => r.spans),
  span: (id, span) => call('GET', `/runs/${id}/trace/${span}`),
  graph: (id, symbol = '') => call('GET', `/runs/${id}/graph?symbol=${encodeURIComponent(symbol)}`),
  pullRequest: (id, title) => call('POST', `/runs/${id}/pull-request`, { title }),
  eventsUrl: (id, after = 0) => `${BASE}/runs/${id}/events?after=${after}`,
};

export default api;
