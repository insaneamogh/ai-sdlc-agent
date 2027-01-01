import { beforeAll, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import Design from './Design';
import load from '@mujoco/mujoco';
import { Runner } from '../robots/runner';
import { World } from '../robots/engine';
import { ARM_START, armModel, MOTORS, SERVOS, sizeArm, sizeRover, START } from './sizing';

let mj;
beforeAll(async () => { mj = await load(); });
const kinds = (r) => r.notes.map((n) => `${n.kind}: ${n.title}`).join('; ');

it('finds the classic mistakes', () => {
  expect(sizeRover({ ...START, battery: 's3', motor: 'tt' }).notes.some((n) => /Too much voltage/.test(n.title))).toBe(true);
  expect(sizeRover({ ...START, load: 4, slope: 25, wheel: 0.07 }).notes.some((n) => /cannot climb/.test(n.title))).toBe(true);
  expect(sizeRover({ ...START, motor: 'jgb37', battery: 's3', driver: 'l298' }).notes.some((n) => /destroys the driver/.test(n.title))).toBe(true);
  expect(sizeRover({ ...START, motor: 'jga25', battery: 's3', driver: 'tb6612', driven: 4 }).notes.some((n) => /destroys the driver/.test(n.title) && /two motors/.test(n.why))).toBe(true);
  expect(kinds(sizeRover({ ...START, motor: 'n20', driver: 'tb6612', slope: 8 }))).not.toContain('bad');
  expect(sizeRover({ ...START, slope: 35 }).notes.some((n) => /slip/.test(n.title))).toBe(true);
});
it('agrees with the simulation on top speed', () => {
  for (const o of [START, { ...START, motor: 'n20', driven: 4 }, { ...START, motor: 'jga25', battery: 's3', driver: 'drv8871', wheel: 0.05, load: 1 }]) {
    const r = sizeRover(o);
    const bot = new Runner(mj, 'rover', { xml: '', meshes: {} }, { place: 'empty', model: r.model });
    expect(bot.world.model.body_mass.reduce((a, b) => a + b, 0)).toBeCloseTo(r.mass, 5);
    bot.machine.tick = () => ['left', 'right', 'left_back', 'right_back'].forEach((n) => { if (bot.world.id('actuator', n) >= 0) bot.world.control(n, r.volts); });
    for (let i = 0; i < 1500; i += 1) bot.tick();
    const v = bot.world.data.qvel[0];
    expect(Math.abs(v - r.flat.speed) / r.flat.speed, `${MOTORS[o.motor].name}: ${v} against ${r.flat.speed}`).toBeLessThan(0.12);
    bot.free();
  }
});
it('an arm holds or falls in physics as the calculation says', () => {
  for (const [servo, payload] of [['mg996r', 0.1], ['sg90', 0.2], ['sts12', 0.3]]) {
    const o = { ...ARM_START, servo, payload };
    const w = new World(mj, armModel(o));
    ['base', 'shoulder', 'elbow', 'wrist'].forEach((j) => w.control(j, 0));
    for (let i = 0; i < 2500; i += 1) w.step();
    const falls = sizeArm(o).joints.some((j) => j.share >= 1);
    expect(Math.abs(w.angle('shoulder')) > 0.5, `${servo} ${w.angle('shoulder')}`).toBe(falls);
    if (!falls) expect(Math.abs(w.force('shoulder'))).toBeCloseTo(sizeArm(o).joints[0].torque, 1);
    w.free();
  }
  expect(SERVOS.sg90.torque).toBeLessThan(1);
});

it('low grip prevents climbing in the calculation and on the ramp', () => {
  for (const grip of [0.3, 0.8]) {
    const r = sizeRover({ ...START, grip, slope: 15 });
    const bot = new Runner(mj, 'rover', { xml: '', meshes: {} }, { place: 'ramp', model: r.model });
    bot.start('robot.drive(0.3, 0.3)\nwait(5)');
    for (let i = 0; i < 2500; i += 1) bot.tick();
    expect(bot.machine.state().x > 1.1).toBe(grip === 0.8);
    expect(r.hill.speed > 0).toBe(grip === 0.8);
    bot.free();
  }
  expect(sizeRover({ ...START, slope: 35 }).hill.speed).toBe(0);
});

it('shows the calculated climb limit and parts check before the controls on phones', () => {
  const page = renderToStaticMarkup(createElement(Design));
  const summary = page.split('>Parts<')[0];
  expect(summary).toContain(`Climbs up to ${sizeRover(START).climbs.toFixed(0)}°`);
  expect(summary).toContain(sizeRover(START).notes[0].title);
});
