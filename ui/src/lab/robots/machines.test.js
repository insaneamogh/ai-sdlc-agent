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
  it('drone flies to a place and lands', () => {
    const r = play(open('drone', 'empty'), 'robot.take_off(0.5)\nprint(robot.position())\nrobot.go_to(0.8, 0.3, 0.7)\nprint(robot.position(), robot.tilt())\nrobot.turn(90)\nrobot.land()\nprint(robot.height())');
    expect(r.log).toEqual([]);
    expect(r.state.x).toBeCloseTo(0.8, 1);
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
