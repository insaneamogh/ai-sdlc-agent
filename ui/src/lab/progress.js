import { useSyncExternalStore } from 'react';

/** What people finished, on this computer only: { 'robot:first-drive': true }. */
const KEY = 'lab.done';
const read = () => { try { return localStorage.getItem(KEY) || '{}'; } catch { return '{}'; } };
const listeners = new Set();
const listen = (f) => { listeners.add(f); window.addEventListener('storage', f); return () => { listeners.delete(f); window.removeEventListener('storage', f); }; };
export function finish(id) {
  const done = JSON.parse(read());
  if (done[id]) return;
  try { localStorage.setItem(KEY, JSON.stringify({ ...done, [id]: true })); } catch { /* private window: it just is not remembered */ }
  listeners.forEach((f) => f());
}
export const useDone = () => JSON.parse(useSyncExternalStore(listen, read));
export const keep = (key, value) => { try { localStorage.setItem(key, value); } catch { /* as above */ } };
export const kept = (key) => { try { return localStorage.getItem(key); } catch { return null; } };
