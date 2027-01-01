import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import Bench, { Inspector } from './Bench';
import { it, expect, vi } from 'vitest';
import { projects, loadProject, checkTasks, openProject, saveProject, changeBoard } from './projects';
import { createSketch } from './sketch';

for (const project of projects) it('runs and completes ' + project.id, () => {
  const config = loadProject(project);
  const original = createSketch(config).advance(100000);
  if (project.id === 'rescue') {
    expect(original.circuit.readings.led.dead).toBe(true);
    config.wires = loadProject(projects[0]).wires;
  } else if (project.id === 'ground') {
    expect(original.circuit.faults.join()).toMatch(/common ground/);
    config.wires.push(['supply.-', 'board.GND']);
  } else if (project.id === 'blocked') {
    config.parts.find(p => p.type === 'button').pressed = true;
    original.refresh(); original.advance(50000);
    expect(original.circuit.readings.led.current).toBe(0);
    config.code = config.code.replace('2000', '15');
  }
  const s = createSketch(config);
  let done = [];
  for (let i = 0; i < 150 && (!i || !done.every(Boolean)); i++) {
    if ([5, 12, 28, 38].includes(i)) {
      for (const p of config.parts) {
        if (p.type === 'button') p.pressed = i === 5 || i === 28;
        if (p.type === 'pot') p.position = i < 28 ? .05 : .98;
        if (p.type === 'ldr') p.lux = 2;
        if (p.type === 'sonar') p.distance = .12;
      }
      s.refresh();
    }
    s.advance(20000);
    done = checkTasks(project, s, done);
    expect(s.circuit.faults).toEqual([]);
  }
  expect(done).toEqual(project.tasks.map(() => true));
});

it('uses a changed obstacle distance on the next trigger', () => {
  const s = createSketch(loadProject(projects.find(p => p.id === 'distance')));
  s.advance(50000);
  expect(s.plot.at(-1)).toBeCloseTo(60, 1);
  s.circuit.parts[0] = { ...s.circuit.parts[0], distance: .1 };
  s.refresh(); s.advance(50000);
  expect(s.plot.at(-1)).toBeCloseTo(10, 1);
  expect(s.circuit.readings.buzzer.hz).toBe(880);
});

it('keeps the old bench when another project opens first and restores each project', () => {
  const old = { ...loadProject(projects[0]), code: 'void loop(){delay(12);}', burnt: ['led'] };
  const store = new Map([['lab.bench', JSON.stringify(old)]]);
  vi.stubGlobal('localStorage', { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) });
  try {
    const second = openProject(projects[1].id);
    second.code = 'void loop(){delay(15);}';
    second.wires = [];
    saveProject(second);
    expect(openProject()).toEqual(second);
    expect(openProject(old.id)).toEqual(old);
    saveProject({ ...old, code: second.code });
    expect(openProject().id).toBe(old.id);
    expect(openProject(projects[1].id)).toEqual(second);
  } finally { vi.unstubAllGlobals(); }
});

it('names the removed wires before switching boards and lets the user cancel', () => {
  const config = { ...loadProject(projects[0]), board: 'esp32', wires: [['board.25', 'led.anode'], ['board.GND', 'led.cathode']] };
  const confirm = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
  vi.stubGlobal('window', { confirm });
  try {
    expect(changeBoard(config, 'uno')).toBeUndefined();
    expect(confirm.mock.calls[0][0]).toMatch(/Pin 25.*led · anode/);
    expect(confirm.mock.calls[0][0]).not.toContain('cathode');
    expect(changeBoard(config, 'uno').wires).toEqual([config.wires[1]]);
    expect(config.wires).toHaveLength(2);
  } finally { vi.unstubAllGlobals(); }
});

it('puts motor readings beside the sketch with jumps in both directions', () => {
  const html = renderToStaticMarkup(createElement(Bench, { start: 'motor' }));
  expect(html).toMatch(/id="lab-scene"[^>]*focus:outline-none.*>Run<.*>Reset<.*Edit code.*Shaft speed.*Inspect part.*id="lab-code"[^>]*focus:outline-none.*View circuit.*Arduino sketch/s);
});

it('rounds motor readings to three significant digits and keeps zero plain', () => {
  const config = loadProject(projects.find(p => p.id === 'motor'));
  const sketch = createSketch(config);
  const readings = () => renderToStaticMarkup(createElement(Inspector, { config, circuit: sketch.circuit }))
    .split('</dl>')[0].replace(/<[^>]+>/g, '');
  expect(readings()).toContain('Shaft speed0rpm');
  sketch.advance(800000);
  expect(readings()).toBe('Voltage4.65VCurrent159mAShaft speed1,460rpm');
});
