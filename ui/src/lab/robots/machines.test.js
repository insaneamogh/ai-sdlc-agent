import { PerspectiveCamera, Vector3 } from 'three';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { Diagnosis, result, programView, startProgram } from './Robots';
import { readFileSync, readdirSync } from 'node:fs';
import { beforeAll, describe, expect, it } from 'vitest';
import load from '@mujoco/mujoco';
import { CASES, LESSONS } from './lessons';
import { MACHINES } from './machines';
import { Runner } from './runner';

let mj;
beforeAll(async () => { mj = await load(); });

const source = (folder) => {
  if (!folder) return { xml: '', meshes: {} };
  const dir = new URL(`../../../public/robots/${folder}/`, import.meta.url).pathname;
  return { xml: readFileSync(`${dir}robot.xml`, 'utf8'), meshes: Object.fromEntries(readdirSync(dir).filter((f) => f.endsWith('.stl')).map((f) => [f, new Uint8Array(readFileSync(dir + f))])) };
};
const open = (id, place, options = {}) => new Runner(mj, id, source(MACHINES[id].folder), { place, ...options });
function play(bot, code, seconds = 60) {
  bot.start(code);
  const from = bot.time;
  while (bot.status === 'running' && bot.time - from < seconds) bot.tick();
  for (let i = 0; i < 300; i += 1) bot.tick();
  return { said: bot.said.map((x) => x.text), over: bot.status === 'done', state: bot.machine.state(), log: bot.machine.log, error: bot.error, met: bot.met };
}

describe('the robots', () => {
  it('rover drives, turns and sees', () => {
    const bot = open('rover', 'empty');
    const a = play(bot, 'robot.forward(1)\nrobot.stop()\nprint(robot.distance())');
    expect(a.over).toBe(true);
    expect(a.state.x).toBeCloseTo(1, 1);
    expect(Math.abs(a.state.y)).toBeLessThan(0.03);
    expect(a.said).toEqual(['None']);
    const b = play(bot, 'robot.turn(90)\nrobot.forward(0.5)\nprint(robot.heading())', 100);
    expect(b.state.y).toBeCloseTo(0.5, 1);
    const c = play(open('rover', 'wall'), 'while True:\n    d = robot.distance()\n    if d is not None and d < 0.25:\n        break\n    robot.drive(0.3, 0.3)\n    wait(0.02)\nrobot.stop()\nprint(robot.distance())');
    expect(Number(c.said[0])).toBeGreaterThan(0.17);
    expect(Number(c.said[0])).toBeLessThan(0.26);
  });
  it('rover follows the line with a P controller', () => {
    const r = play(open('rover', 'line'), 'laps = 0\nwhile time() < 30:\n    e = robot.line()\n    if e is None:\n        print("lost")\n        break\n    robot.drive(0.2 + 0.12 * e, 0.2 - 0.12 * e)\n    wait(0.02)\nrobot.stop()', 40);
    expect(r.said).toEqual([]);
    expect(r.over).toBe(true);
  });
  it('arm reaches points and picks up a cube', () => {
    const bot = open('arm', 'table');
    const a = play(bot, 'robot.move_to(0.2, 0.05, 0.12)\nprint(robot.position())\nrobot.move(elbow=60, wrist=100)\nprint(robot.angles()["elbow"])');
    const [x, y, z] = a.said[0].match(/-?[\d.]+/g).map(Number);
    expect(Math.hypot(x - 0.2, y - 0.05, z - 0.12)).toBeLessThan(0.012);
    expect(Math.abs(Number(a.said[1]) - 60)).toBeLessThan(3);
    const b = play(open('arm', 'table'), 'x, y, z = robot.see("red")\nrobot.open()\nrobot.move_to(x, y, 0.09)\nrobot.move_to(x, y, 0.015)\nrobot.close()\nprint(robot.holding())\nrobot.move_to(x, y, 0.1)\nprint(robot.holding())\nrobot.move_to(0.16, 0.18, 0.1)\nrobot.move_to(0.16, 0.18, 0.02)\nrobot.open()\nrobot.move_to(0.16, 0.18, 0.1)\nprint(robot.see("red"))');
    expect(b.said.slice(0, 2)).toEqual(['red', 'red']);
  });
  it('balancer stays up only with control', () => {
    const none = play(open('balancer', 'empty'), 'while time() < 3:\n    wait(0.01)');
    expect(none.state.fell).toBe(true);
    const pd = play(open('balancer', 'empty'), 'while time() < 8:\n    if time() > 7.9: print(robot.fallen())\n    t = 0.035 * robot.tilt() + 0.0035 * robot.tilt_speed() + 0.12 * robot.position() + 0.12 * robot.speed()\n    robot.torque(t)\n    wait(0.005)');
    expect(pd.said).toContain('False');
    expect(pd.said).not.toContain('True');
  });
  it('lets the balancer fall after the run without changing the result or marks', () => {
    const bot = open('balancer', 'empty');
    const lesson = LESSONS.find((l) => l.id === 'balance');
    bot.tasks = lesson.tasks;
    play(bot, lesson.solution.replace('6.2', '5.8'));
    expect(bot.now.fell).toBe(false);
    for (let i = 0; i < 5000; i += 1) bot.tick();
    expect(bot.machine.state().fell).toBe(true);
    expect(bot.now.fell).toBe(false);
    expect(bot.met).toEqual(new Set([0]));
    expect(bot.status).toBe('done');
    expect(bot.machine.log).toEqual([]);
    expect(bot.canStop).toBe(false);
    bot.free();
  });
  it('drone flies to a place and lands', () => {
    const r = play(open('drone', 'empty'), 'robot.take_off(0.5)\nprint(robot.position())\nrobot.go_to(0.8, 0.3, 0.7)\nprint(robot.position(), robot.tilt())\nrobot.turn(90)\nrobot.land()\nprint(robot.height())');
    expect(r.log).toEqual([]);
    expect(r.state.x).toBeCloseTo(0.8, 1);
  });
  it('points to Start over when the dog falls during a run', () => {
    const bot = open('dog', 'empty');
    bot.start('wait(2)');
    bot.world.place('trunk', [0, 0, 0.3], [0, 1, 0, 0]);
    bot.world.forward();
    bot.tick();
    expect(bot.machine.log.map(l => l.text)).toContain('The dog fell over. Press Start over and try a lower speed.');
    bot.free();
  });

  it('dog walks and turns', () => {
    const r = play(open('dog', 'empty'), 'wait(0.5)\nprint(robot.position(), robot.tilt())\nrobot.forward(1)\nprint(robot.position(), robot.tilt(), robot.heading())\nrobot.turn(90)\nprint(robot.position(), robot.heading())\nrobot.sit()\nprint(robot.position(), robot.tilt())\nrobot.stand()\nprint(robot.position())');
    expect(r.state.fell).toBe(false);
    expect(r.over).toBe(true);
  });
});

it('no program can freeze the page, or cheat a lap by turning on the spot', () => {
  const bot = open('rover', 'line');
  bot.start('while True:\n    x = [sum(range(10000)) for i in range(5000)]');
  const slow = [];
  for (let i = 0; i < 20; i += 1) { const t = performance.now(); bot.advance(0.016); slow.push(performance.now() - t); }
  expect(slow.sort((a, b) => a - b)[17]).toBeLessThan(60);
  bot.free();
  const cheat = open('rover', 'line');
  cheat.tasks = LESSONS.find((l) => l.id === 'line-fast').tasks;
  expect(play(cheat, 'robot.turn(360)\nrobot.drive(0.55, 0.55)\nwait(0.13)\nrobot.stop()').met.has(1)).toBe(false);
  cheat.free();
});

describe('the lessons', () => {
  for (const l of LESSONS) {
    it(`${l.id}: the solution meets every task, the first program does not`, () => {
      const right = open(l.robot, l.place);
      right.tasks = l.tasks;
      const r = play(right, l.solution, 80);
      if (l.robot === 'balancer') {
        expect(right.now.fell).toBe(false);
        const samples = [...right.curves.values()][0];
        expect(samples[100][0] - samples[0][0]).toBeCloseTo(0.4, 5);
      }
      expect({ error: r.error, missing: l.tasks.filter((_, i) => !r.met.has(i)).map((t) => t.text), state: r.met.size === l.tasks.length ? null : r.state, said: r.met.size === l.tasks.length ? null : r.said.slice(-4) }).toEqual({ error: null, missing: [], state: null, said: null });
      right.free();
      const first = open(l.robot, l.place);
      first.tasks = l.tasks;
      const f = play(first, l.code, 30);
      expect(f.error).toBe(null);
      expect(f.met.size).toBeLessThan(l.tasks.length);
      first.free();
    });
  }
  for (const c of CASES) it(`${c.id}: the fault shows in the numbers`, () => {
    const say = (fault) => { const bot = open(c.robot, c.place, { fault }); const r = play(bot, c.code, 30); bot.free(); expect(r.error).toBe(null); return r.said; };
    const [bad, good] = [say(c.fault), say(null)];
    if (process.env.SHOW) console.log(c.id, '\nBROKEN', bad.slice(-9).join(' | '), '\nFINE  ', good.slice(-9).join(' | '));
    expect(bad).not.toEqual(good);
  });
});

it('ends wheel commands and explains a missing call', () => {
  const bot = open('rover', 'empty');
  expect(Math.abs(play(bot, 'robot.drive(0.3, 0.3)\nwait(1)').state.left)).toBeLessThan(0.02);
  expect(play(bot, 'robot.stop').error.message).toContain('robot.stop()');
  bot.free();
});

it('holds a low hover until Stop lands and cuts power', () => {
  const bot = open('drone', 'empty');
  expect(play(bot, 'robot.take_off(0.4)').state.z).toBeCloseTo(0.4, 1);
  for (let i = 0; i < 2500; i += 1) bot.tick();
  expect(bot.machine.state().z).toBeCloseTo(0.4, 1);
  bot.stop();
  for (let i = 0; i < 3000; i += 1) bot.tick();
  expect(bot.machine.state().on).toBe(false);
  bot.free();
});

it.each([
  ['first-drive', (s) => s + 'robot.forward(0.5)', 1],
  ['first-drive', (s) => s.replace(/forward\(0\.5\)\s*$/, 'forward(1.1)'), 1],
  ['maze', (s) => s.replace('robot.forward(0.08)', 'robot.forward(0.08)\n            robot.back(0.6)'), 2],
  ['line-p', () => 'wait(10)\nrobot.drive(0.2, 0.2)\nwait(0.2)\nrobot.stop()', 0],
  ['line-p', (s) => s.replace('time() < 25', 'time() < 12') + 'wait(14)', 1],
  ['load', () => 'print(robot.load("shoulder"))\nrobot.move(shoulder=80)\nwait(1)\nprint(robot.load("shoulder"))', 1],
  ['hoops', () => 'robot.take_off(0.6)\nrobot.go_to(0.71, 0, 0.6)\nrobot.go_to(0, 0, 0.6)', 0],
  ['tune', () => 'robot.tune(kp=9)\nfor i in range(230):\n    plot("x", 0.6)', 1],
])('%s rejects a shortcut', (id, program, mark) => {
  const l = LESSONS.find((x) => x.id === id);
  const bot = open(l.robot, l.place);
  bot.tasks = l.tasks;
  const r = play(bot, program(l.solution));
  expect(r.error).toBeNull();
  expect(r.met.has(mark)).toBe(false);
  if (id === 'tune') expect(r.met.size).toBe(0);
  bot.free();
});

it('grades the flight independently of plot labels', () => {
  const l = LESSONS.find((x) => x.id === 'tune');
  const bot = open(l.robot, l.place);
  bot.tasks = l.tasks;
  expect(play(bot, l.solution.replace('plot("x"', 'plot("position"')).met.size).toBe(2);
  bot.free();
});

it('sees a line only on the painted track', () => {
  for (const place of MACHINES.rover.places) {
    const bot = open('rover', place);
    const [reading] = play(bot, 'print(robot.line())').said;
    if (place === 'line') expect(Math.abs(Number(reading))).toBeLessThanOrEqual(1);
    else expect(reading).toBe('None');
    bot.free();
  }
});

it('limits noisy readings at the edge of the line', () => {
  const bot = open('rover', 'line');
  bot.world.data.qpos[1] = 0.04;
  bot.world.forward();
  const r = play(bot, 'for i in range(100):\n    print(robot.line())');
  expect(r.error).toBeNull();
  expect(Math.max(...r.said.map((x) => Math.abs(Number(x))))).toBe(1);
  bot.free();
});

it('locks diagnosis until a run gives readings', () => {
  const test = CASES[0];
  const bot = open(test.robot, test.place, { fault: test.fault });
  const choices = () => renderToStaticMarkup(createElement(Diagnosis, { test, observed: Boolean(bot.said.length && bot.used.size) }));
  expect(choices()).toContain('disabled');
  play(bot, test.code);
  expect(choices()).not.toContain('disabled=""');
  bot.free();
});

it('wheel readings are immutable tuples', () => {
  const bot = open('rover', 'empty');
  expect(play(bot, 'robot.wheels().append(3)').error.message).toContain('tuple');
  bot.free();
});

it.each([180, 270, 360, -180, -270, -360])('flies a signed %i degree turn', (angle) => {
  const bot = open('drone', 'empty');
  bot.start(`robot.take_off(0.4)\nrobot.turn(${angle})`);
  let last = 0;
  let total = 0;
  while (bot.status === 'running' && bot.time < 15) {
    bot.tick();
    const r = bot.world.turned('cf2');
    const yaw = Math.atan2(r[3], r[0]);
    total += Math.atan2(Math.sin(yaw - last), Math.cos(yaw - last));
    last = yaw;
  }
  expect(bot.status).toBe('done');
  expect(Math.abs(total * 180 / Math.PI - angle)).toBeLessThan(1.1);
  bot.free();
});

it('an edited program loses the paused line and runs the new source', () => {
  const bot = open('rover', 'empty');
  const old = 'wait(1)\nprint("old")';
  const code = 'print("new")';
  startProgram(bot, old);
  bot.step();
  for (let i = 0; i < 550; i += 1) bot.tick();
  expect(programView(bot, old, bot).status).toBe('paused');
  expect(programView(bot, code, bot)).toMatchObject({ status: 'edited', line: 0, error: null });
  const fresh = open('rover', 'empty');
  startProgram(fresh, code);
  fresh.tick();
  expect(fresh.said.map((x) => x.text)).toEqual(['new']);
  fresh.free();
  bot.free();
});

it('the first lesson examples run as printed', () => {
  const calls = LESSONS[0].idea.new.match(/[\w.]+\(-?\d+\)/g);
  expect(calls).toHaveLength(3);
  const bot = open('rover', 'room');
  const r = play(bot, calls.join('\n'));
  expect(r.error).toBeNull();
  expect(r.state.x).toBeCloseTo(1, 1);
  bot.free();
});

it.each([[1440, 621, 544], [390, 340, 390]])('frames the rover and disc at %i px', (_, width, height) => {
  const { eye, target } = LESSONS[0].camera;
  const camera = new PerspectiveCamera(width < height ? 55 : 40, width / height, 0.01, 100);
  camera.position.set(...eye);
  camera.lookAt(...target);
  camera.updateMatrixWorld();
  for (const centre of [0, 2.05]) {
    for (const x of [-0.14, 0.14]) for (const z of [-0.14, 0.14]) {
      const p = new Vector3(centre + x, centre ? 0 : 0.1, z).project(camera);
      expect(Math.max(Math.abs(p.x), Math.abs(p.y))).toBeLessThan(1);
    }
  }
});

it.each(Object.keys(MACHINES))('%s hides Stop once it settles', (id) => {
  const bot = open(id);
  bot.start('wait(0.1)');
  expect(bot.canStop).toBe(true);
  for (let i = 0; i < 5 / bot.world.dt; i += 1) bot.tick();
  for (let i = 0; i < 500; i += 1) {
    bot.tick();
    expect(bot.canStop).toBe(false);
  }
  bot.free();
});

it('reports the measured end of the first drive, including stops and errors', () => {
  const lesson = LESSONS.find(l => l.id === 'first-drive');
  for (const [code, message] of [[lesson.code, /turned.*1\.42 m/], [lesson.solution, /on the disc/], ['robot.bad()', /failed/i], ['wait(10)', /stopped/i]]) {
    const bot = open('rover', lesson.place);
    bot.tasks = lesson.tasks;
    play(bot, code, code === 'wait(10)' ? 1 : 60);
    if (bot.status === 'running') bot.stop();
    expect(result(lesson, bot)).toMatch(message);
    bot.free();
  }
});

it('counts repeated warnings and stops timing balance at the fall', () => {
  const lesson = LESSONS.find(l => l.id === 'balance');
  const bot = open('balancer', 'empty');
  bot.tasks = lesson.tasks;
  play(bot, lesson.code);
  expect(bot.status).toBe('done');
  expect(bot.machine.log.map(l => l.text)).toContain('It fell over. Press Run to try again.');
  expect(result(lesson, bot)).toContain('2.07');
  bot.free();
  const limited = open('balancer', 'empty');
  play(limited, 'robot.torque(1)\nrobot.torque(-1)');
  const limits = limited.machine.log.filter(l => l.text.includes('torque'));
  expect(limits).toHaveLength(1);
  expect(limits[0].count).toBe(2);
  limited.free();
});
