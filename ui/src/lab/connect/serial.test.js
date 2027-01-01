import { expect, it, vi } from 'vitest';
import { armReadings } from './Connect';
import { Answers, askPosition, connect, readings, turnedBy } from './serial';

it('reads numbers from what boards print', () => {
  expect(readings('tilt:3.25 speed = -1e2')).toEqual([['tilt', 3.25], ['speed', -100]]);
  expect(readings('1, 2.5;3')).toEqual([['value 1', 1], ['value 2', 2.5], ['value 3', 3]]);
  expect(readings('Hello 3 worlds')).toEqual([]);
  expect(readings('')).toEqual([]);
});
it('speaks to servos in their protocol, and only reads', () => {
  expect([...askPosition(1)]).toEqual([0xff, 0xff, 0x01, 0x04, 0x02, 0x38, 0x02, 0xbe]); // the example in Feetech's manual
  const answer = [0xff, 0xff, 0x01, 0x04, 0x00, 0x18, 0x05, 0xdd]; // position 0x0518 = 1304
  const a = new Answers();
  expect(a.add([0x00, 0xff])).toEqual([]);
  expect(a.add(answer.slice(0, 5))).toEqual([]);
  expect(a.add(answer.slice(5))).toEqual([{ id: 1, error: 0, position: 1304 }]);
  expect(a.add([...answer.slice(0, 7), 0x00, ...answer])).toHaveLength(1); // a broken packet is skipped
  expect(a.add([...askPosition(1), ...answer])).toEqual([{ id: 1, error: 0, position: 1304 }]); // half duplex: we hear ourselves
  expect(turnedBy(100, 4000)).toBeCloseTo((196 * 360) / 4096);
});

it('gives the port back, also when the device no longer listens', async () => {
  for (const stuck of [false, true]) {
    let give;
    const port = {
      open: async () => {}, close: vi.fn(async () => { if (port.readable.locked || port.writable.locked) throw new Error('locked'); }),
      readable: new ReadableStream({ start(c) { give = c; } }), writable: new WritableStream({ write: () => (stuck ? new Promise(() => {}) : undefined) }),
    };
    vi.stubGlobal('navigator', { serial: { requestPort: async () => port } });
    const got = [];
    const device = await connect(9600, (d) => got.push(...d), () => {});
    give.enqueue(Uint8Array.from([1, 2]));
    device.send('hello').catch(() => {});
    await new Promise((r) => { setTimeout(r, 20); });
    await device.close();
    expect(got).toEqual([1, 2]);
    expect(port.close).toHaveBeenCalledTimes(1);
  }
  vi.unstubAllGlobals();
}, 5000);

it('ages each servo independently and never substitutes the reference pose', () => {
  const seen = { 1: { position: 1024, time: 100 }, 2: { position: 200, time: 900 } };
  const zero = { 1: 0, 2: 200 };
  expect(armReadings(seen, zero, {}, 950).base.angle).toBe(90);
  const arm = armReadings(seen, zero, {}, 1200);
  expect(arm.base).toMatchObject({ old: true, angle: null });
  expect(arm.shoulder.angle).toBe(90);
  expect(arm.elbow.angle).toBeNull();
  expect(armReadings(seen, {}, {}, 950).base.angle).toBeNull();
});
