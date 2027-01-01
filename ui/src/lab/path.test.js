import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { PageMenu } from '../components/Sidebar';
import { Segmented } from '../coding/ui';
import { expect, it } from 'vitest';
import { projects } from './bench/projects';
import { COMPONENTS } from './how/components';
import { nextStep, PATH } from './path';
import { CASES, LESSONS } from './robots/lessons';
import { ROBOTS } from './robots/words';

it('the path covers everything once, and every link leads somewhere', () => {
  const ids = PATH.flatMap((s) => s.steps.map((x) => x.id));
  expect(new Set(ids).size).toBe(ids.length);
  expect([...ids].sort()).toEqual([...LESSONS.map((l) => `robot:${l.id}`), ...CASES.map((c) => `case:${c.id}`), ...projects.map((p) => `bench:${p.id}`)].sort());
  const how = new Set(COMPONENTS.map((c) => c.id));
  const linked = [...LESSONS.flatMap((l) => l.how), ...PATH.flatMap((s) => s.read.map(([id]) => id)), ...Object.values(ROBOTS).flatMap((r) => Object.values(r.parts).map((p) => p[2]))];
  expect(linked.filter((id) => !how.has(id))).toEqual([]);
});

it('Next follows every pair, including changes of activity', () => {
  const path = PATH.flatMap((section) => section.steps);
  path.forEach((step, i) => expect(nextStep(step.id)).toEqual(path[i + 1]));
});

it('shows the current phone page and includes the last lab destination', () => {
  const menu = renderToStaticMarkup(createElement(PageMenu, { path: '/lab/robots/arm' }));
  expect(menu).toMatch(/Robots<\/summary>/);
  expect(menu).toContain('href="#/lab/connect"');
  expect(menu.match(/aria-current="page"/g)).toHaveLength(1);
});

it('groups native radio buttons so arrow keys change the selection', () => {
  const options = ['Rover', 'Arm'].map(value => ({ value, label: value }));
  const html = renderToStaticMarkup(createElement(Segmented, { value: 'Rover', options, onChange() {} }));
  const names = [...html.matchAll(/type="radio"[^>]*name="([^"]+)"/g)].map(m => m[1]);
  expect(names).toHaveLength(2);
  expect(names[0]).toBe(names[1]);
  expect(html.match(/checked=""/g)).toHaveLength(1);
});
