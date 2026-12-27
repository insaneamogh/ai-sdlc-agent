// Every request the page makes to the server
const BASE = '/api';

async function send(method, path, body) {
  const answer = await fetch(BASE + path, { method, headers: { 'Content-Type': 'application/json' }, body: body && JSON.stringify(body) });
  if (!answer.ok) throw new Error((await answer.json()).detail);
  return answer.status === 204 ? null : answer.json();
}

export const loadNotes = (word) => send('GET', `/notes?search=${encodeURIComponent(word)}`);
export const saveNote = (text) => send('POST', '/notes', { text });
export const removeNote = (id) => send('DELETE', `/notes/${id}`);
