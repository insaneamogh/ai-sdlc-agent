// Coding sessions. Accounts, keys and connections are in ../api.js.
const BASE = '/api/v1/sessions';

async function call(method, path, body, raw) {
  let res;
  try {
    res = await fetch(BASE + path, { method, headers: body ? { 'Content-Type': 'application/json' } : undefined, body: body ? JSON.stringify(body) : undefined, ...(raw && { body: raw }) });
  } catch {
    throw new Error('Could not reach the server. Check that it is running.');
  }
  const text = await res.text();
  let data = text;
  try { data = text ? JSON.parse(text) : null; } catch { /* plain text, such as a diff */ }
  if (!res.ok) {
    if (res.status === 401) window.dispatchEvent(new Event('signed-out'));
    const detail = Array.isArray(data?.detail) ? data.detail.map((d) => `${d.loc?.at(-1)}: ${d.msg}`).join('. ') : data?.detail;
    throw new Error(detail || (res.status >= 500 ? 'The server had a problem. Try again.' : `Request failed (${res.status})`));
  }
  return data;
}

export default {
  capabilities: () => call('GET', '/capabilities'),
  recent: () => call('GET', '?limit=30'),
  start: (body) => call('POST', '', body),
  upload: (blob) => call('POST', '/uploads', undefined, blob),
  read: (id) => call('GET', `/${id}`),
  change: (id, change) => call('PATCH', `/${id}`, change),
  remove: (id) => call('DELETE', `/${id}`),
  message: (id, text, mode) => call('POST', `/${id}/messages`, { text, mode }),
  approve: (id, approval, allowed, always = false) => call('POST', `/${id}/approvals/${approval}`, { allowed, always }),
  undo: (id) => call('POST', `/${id}/undo`),
  cancel: (id) => call('POST', `/${id}/cancel`),
  diff: (id) => call('GET', `/${id}/diff`),
  trace: (id) => call('GET', `/${id}/trace`),
  span: (id, span) => call('GET', `/${id}/trace/${span}`),
  graph: (id, symbol = '') => call('GET', `/${id}/graph?symbol=${encodeURIComponent(symbol)}`),
  pullRequest: (id, title) => call('POST', `/${id}/pull-request`, { title }),
  codeUrl: (id) => `${BASE}/${id}/code.zip`,
  eventsUrl: (id, after = 0) => `${BASE}/${id}/events?after=${after}`,
};
