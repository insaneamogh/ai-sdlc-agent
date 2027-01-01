import React, { useState } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, expect, it, vi } from 'vitest';
import Hardware from './Hardware';
import Insight from './Insight';

vi.mock('react', async (original) => ({
  ...await original(), useState: vi.fn(), useEffect: () => {}, useCallback: (fn) => fn,
}));

let remove;
vi.mock('../coding/ui', async (original) => {
  const ui = await original();
  return { ...ui, Button: (props) => {
    if (props['aria-label'] === 'Delete this analysis') remove = props.onClick;
    return <ui.Button {...props} />;
  } };
});

afterEach(() => { remove = null; vi.unstubAllGlobals(); });

it.each([
  [() => new Response('', { status: 500 }), 'The server had a problem. Try again.'],
  [() => Promise.reject(new TypeError('offline')), 'Could not reach the server.'],
])('keeps the analysis open for another delete attempt on failure', async (fail, message) => {
  const hash = '#/explain/a/map';
  vi.stubGlobal('window', { location: { hash }, confirm: () => true, dispatchEvent: vi.fn() });
  vi.stubGlobal('fetch', vi.fn().mockImplementationOnce(fail).mockResolvedValue(new Response('')));
  const state = [{ name: 'Shop', source: { type: 'git' } }, { findings: [] }];
  function header() {
    let index = 0;
    useState.mockImplementation((initial) => {
      const key = index++;
      return [state[key] ?? initial, (value) => { state[key] = value; }];
    });
    return renderToStaticMarkup(Insight({ id: 'a', tab: 'map' }).props.children[0]);
  }
  header();
  await remove();
  expect(window.location.hash).toBe(hash);
  expect(window.dispatchEvent).not.toHaveBeenCalled();
  remove = null;
  const html = header();
  expect(html).toContain('role="alert"');
  expect(html).toContain(message);
  await remove();
  expect(window.location.hash).toBe('/');
  expect(window.dispatchEvent.mock.calls[0][0].type).toBe('work-changed');
});

it.each(['new', 'experienced'])('shows loop wait time without inferring sensor reads for %s', (level) => {
  useState.mockImplementation((initial) => [initial, vi.fn()]);
  const loop = { file: 'car.ino', line: 5, pause: 250, delays: [] };
  const programs = [{ root: '', kind: 'arduino', loop, serial: [], libraries: [] }];
  const hardware = { programs, findings: [], boards: [], pins: [], buses: [], interrupts: [], robots: [], unreadable: [], circuits: [] };
  const html = renderToStaticMarkup(<Hardware data={{ hardware, findings: [] }} level={level} />);
  expect(html).toContain('time spent waiting in each loop');
  expect(html).not.toMatch(/standing still|looks at its sensors|does nothing in between/);
});
