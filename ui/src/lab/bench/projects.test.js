import { it, expect } from 'vitest';
import { projects, loadProject, checkTasks } from './projects';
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
