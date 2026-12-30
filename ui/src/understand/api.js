import { request } from '../coding/api';

const BASE = '/api/v1/insights';
const call = (method, path, body) => request(BASE, method, path, body);
const q = encodeURIComponent;

/** Whether a model key is connected, or an agent on this computer was chosen to answer. */
export const canThink = (user) => !!user.agent || Object.keys(user.providers).length > 0;

export default {
  recent: () => call('GET', ''),
  start: (source, level = localStorage.getItem('reader') || 'new') => call('POST', '', { source, level }),
  story: (id, level) => call('POST', `/${id}/story`, { level }),
  read: (id) => call('GET', `/${id}`),
  remove: (id) => call('DELETE', `/${id}`),
  result: (id) => call('GET', `/${id}/result`),
  file: (id, path) => call('GET', `/${id}/file?path=${q(path)}`),
  symbol: (id, target) => call('GET', `/${id}/symbol?target=${q(target)}`),
  search: (id, text) => call('GET', `/${id}/search?q=${q(text)}`),
  impact: (id, target) => call('GET', `/${id}/impact?target=${q(target)}`),
  context: (id, question) => call('GET', `/${id}/context?q=${q(question)}`),
  document: (id, name) => call('GET', `/${id}/documents/${name}.md`),
  fixes: (id, ids) => call('POST', `/${id}/fixes.md`, { ids }),
  explain: (id, body) => call('POST', `/${id}/explain`, body),
  review: (id, depth = 'balanced') => call('POST', `/${id}/review`, { depth }),
  trace: (id, body) => call('POST', `/${id}/trace`, body),
  reading: (id) => call('GET', `/${id}/reading`),
  fix: (id, ids) => call('POST', `/${id}/fix`, { ids }),
};
