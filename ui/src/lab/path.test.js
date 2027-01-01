import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { PageMenu } from '../components/Sidebar';
import { Segmented } from '../coding/ui';
import { expect, it, vi } from 'vitest';
import Editor from './Editor';
import { loadProject, projects } from './bench/projects';
import { COMPONENTS } from './how/components';
import { nextStep, PATH } from './path';
import { FREE } from './robots/Robots';
import { CASES, LESSONS } from './robots/lessons';
import { ROBOTS } from './robots/words';
import lineCode from './run/line.ino?raw';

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

it('keeps space for the keyboard hint before the editor gets focus', () => {
  const html = renderToStaticMarkup(createElement(Editor, { value: 'pass' }));
  expect(html).toMatch(/<p class="[^"]*invisible[^"]*group-focus-within:visible[^"]*">Esc, then Tab/);
});

it('Escape keeps the caret in place and lets the browser tab either way', () => {
  let input;
  function Probe() {
    const editor = Editor({ value: 'pass' });
    input = editor.props.children[1].props.children.props.children[1].props;
    return editor;
  }
  renderToStaticMarkup(createElement(Probe));
  for (const shiftKey of [false, true]) {
    const currentTarget = { selectionStart: 0, selectionEnd: 0, blur: vi.fn() };
    const preventDefault = vi.fn();
    input.onKeyDown({ key: 'Escape', currentTarget });
    if (shiftKey) input.onKeyDown({ key: 'Shift', currentTarget });
    expect(currentTarget.blur).not.toHaveBeenCalled();
    input.onKeyDown({ key: 'Tab', shiftKey, currentTarget, preventDefault });
    expect(preventDefault).not.toHaveBeenCalled();
  }
});

it('keeps example comments within 52 columns in the editor', () => {
  const programs = [...LESSONS.flatMap(l => [l.code, l.solution]), ...CASES.map(c => c.code),
    ...Object.values(FREE), lineCode, ...projects.map(p => loadProject(p).code)];
  const lines = programs.flatMap(code => code.split('\n'));
  expect(lines.filter(line => line.length > 52 && /#(?!include)|\/\//.test(line))).toEqual([]);
});
