import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import Export from './Export';
import { LESSONS } from './lessons';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { ADAPTERS, lacking, mainFile } from './adapters';

/** Stand-ins for the hardware: time that runs by itself, and wheels that follow their power. */
const FAKES = {
  'machine.py': `import clocked
class Pin:
    IN, OUT, IRQ_RISING, IRQ_FALLING = 0, 1, 1, 2
    all = {}
    def __init__(self, n, mode=0): self.n, self.v = n, 0; Pin.all[n] = Pin.all.get(n, self); self.__dict__ = Pin.all[n].__dict__
    def irq(self, f, edges): self.f = f
    def value(self, v=None):
        if v is None: return self.v
        self.v = int(v)
class PWM:
    all = []
    def __init__(self, pin, freq=0): self.d = 0; PWM.all.append(self)
    def duty_u16(self, d): assert 0 <= d <= 65535; self.d = d
class I2C:
    def __init__(self, *a, **k): pass
    def writeto_mem(self, *a): pass
    def readfrom_mem(self, *a):
        v = int(clocked.gyro * 131) & 65535
        return bytes([v >> 8, v & 255])
def time_pulse_us(pin, level, timeout): return 2915
`,
  'clocked.py': `gyro, now, rest = 0.0, 0, [0.0, 0.0]
speed = [0.0, 0.0]
def go(us):
    """Two wheels with a little inertia."""
    global now, gyro
    from machine import PWM, Pin
    now += us
    if len(PWM.all) < 2: return
    for i, (a, b, enc, d) in enumerate([(26, 27, 34, 35), (32, 13, 36, 39)]):
        part = PWM.all[i].d / 65535 * (Pin.all[a].v - Pin.all[b].v)
        speed[i] += (part * 0.7 - speed[i]) * min(1, us / 60000)
        rest[i] += speed[i] * us / 1e6 / (6.2832 * 0.033) * 960
        while abs(rest[i]) >= 1:
            s = 1 if rest[i] > 0 else -1
            rest[i] -= s
            p = Pin.all[enc]
            p.v = 1 - p.v
            Pin.all[d].v = p.v if s < 0 else 1 - p.v
            p.f(p)
    gyro = (speed[1] - speed[0]) / 0.162 * 57.2958
`,
  'time.py': `import clocked
def ticks_us(): clocked.go(50); return clocked.now
def ticks_ms(): clocked.go(20); return clocked.now // 1000
def ticks_add(a, b): return a + b
def ticks_diff(a, b): return a - b
def sleep_ms(x): clocked.go(x * 1000)
def sleep_us(x): clocked.go(x)
`,
};

it('the rover file drives, turns and measures on a stand-in for the hardware', () => {
  const dir = mkdtempSync(join(tmpdir(), 'rover-'));
  Object.entries({ ...FAKES, 'robot.py': ADAPTERS.rover.code, 'main.py': mainFile('robot.forward(0.5)\nprint(robot.wheels(), robot.heading())\nrobot.turn(90)\nprint(robot.heading(), robot.distance(), time() > 1)') }).forEach(([n, t]) => writeFileSync(join(dir, n), t));
  // "time" is built into Python, so the stand-in has to be put in place by hand.
  const out = execFileSync('python3', ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(dir)}); del sys.modules["time"]\nimport importlib.util as u\ns = u.spec_from_file_location("time", ${JSON.stringify(join(dir, 'time.py'))}); m = u.module_from_spec(s); sys.modules["time"] = m; s.loader.exec_module(m)\nexec(open(${JSON.stringify(join(dir, 'main.py'))}).read())`], { timeout: 50000 }).toString().trim().split('\n');
  const [l, r, h] = out[0].match(/-?[\d.]+/g).map(Number);
  expect(Math.abs(l - 0.5)).toBeLessThan(0.02);
  expect(Math.abs(r - 0.5)).toBeLessThan(0.02);
  expect(Math.abs(h)).toBeLessThan(2);
  const [turned, distance] = out[1].split(' ');
  expect(Math.abs(Number(turned) - 90)).toBeLessThan(4);
  expect(Number(distance)).toBeCloseTo(0.5, 2);
  expect(out[1]).toContain('True');
});
it('the rover is off after a sensor failed, and keeps to its limits', () => {
  const dir = mkdtempSync(join(tmpdir(), 'rover-'));
  const program = 'robot.forward(1, -0.5)\nprint(sum(robot.wheels()) / 2)\ntry:\n    robot.distance("left")\nexcept ValueError:\n    print("one sensor")\nrobot.drive(0.4, 0.4)\nwait(0.3)\ndef broken(*a): raise OSError("I2C")\nrobot.bus.readfrom_mem = broken\nwait(0.3)';
  Object.entries({ ...FAKES, 'robot.py': ADAPTERS.rover.code, 'main.py': mainFile(program) }).forEach(([n, t]) => writeFileSync(join(dir, n), t));
  const out = execFileSync('python3', ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(dir)}); del sys.modules["time"]\nimport importlib.util as u\ns = u.spec_from_file_location("time", ${JSON.stringify(join(dir, 'time.py'))}); m = u.module_from_spec(s); sys.modules["time"] = m; s.loader.exec_module(m)\ntry:\n    exec(open(${JSON.stringify(join(dir, 'main.py'))}).read())\nexcept OSError as e:\n    from machine import PWM, Pin\n    print("stopped by", e, [p.d for p in PWM.all], Pin.all[33].v)`], { timeout: 50000 }).toString();
  expect(out).toContain('limited -0.5');
  expect(Number(out.match(/^([\d.]+)$/m)[1])).toBeCloseTo(1, 1); // forward, as in the simulator
  expect(out).toContain('one sensor');
  expect(out).toContain('stopped by I2C [0, 0] 0');
});
it('all files are valid Python, and missing commands are named', () => {
  for (const a of Object.values(ADAPTERS)) execFileSync('python3', ['-c', 'import ast, sys; ast.parse(sys.stdin.read())'], { input: a.code });
  expect(lacking('arm', 'robot.move(elbow=3)\nrobot.move_to(1, 2, 3)  # robot.see()')).toEqual(['move_to()']);
  expect(lacking('rover', 'robot.distance()\nrobot.distance("front")')).toEqual([]);
  expect(lacking('rover', 'robot.distance("left")')).toEqual(['Use distance() to look straight ahead.']);
});

it('leaves computed angles to robot.py and explains the sensor limit for computed sides', () => {
  expect(lacking('arm', 'a = 20\nrobot.move(base=a, wrist=-a, elbow=a + 5)')).toEqual([]);
  expect(lacking('rover', 's = "front"\nrobot.distance(s)')).toEqual(['The real robot only has a front sensor.']);
  expect(lacking('rover', 'def room(side):\n    return robot.distance(side)')).toEqual(['The real robot only has a front sensor.']);
});

it('stops on a lost echo, retries and times out', () => {
  const lesson = LESSONS.find((l) => l.id === 'stop-in-time');
  for (const program of [lesson.code, lesson.solution]) {
    const dir = mkdtempSync(join(tmpdir(), 'echo-'));
    const sensor = `calls = 0
def time_pulse_us(*args):
    global calls
    calls += 1
    assert calls < 100
    if calls == 1: return 7000
    if calls == 2:
        assert all(p.d for p in PWM.all)
        import time
        sleep = time.sleep_ms
        def check_stop(ms):
            assert not any(p.d for p in PWM.all)
            sleep(ms)
        time.sleep_ms = check_stop
    if calls > 2: assert not any(p.d for p in PWM.all)
    return -1
`;
    Object.entries({ ...FAKES, 'fake_time.py': FAKES['time.py'], 'machine.py': FAKES['machine.py'] + sensor, 'robot.py': ADAPTERS.rover.code, 'main.py': mainFile(program) + 'import machine; assert machine.calls > 3 and time() < 10' }).forEach(([n, t]) => writeFileSync(join(dir, n), t));
    const out = execFileSync('python3', ['-c', 'import sys, fake_time; sys.modules["time"] = fake_time; import main'], { cwd: dir, timeout: 5000 });
    expect(out.toString()).toContain('No echo');
    writeFileSync(join(dir, 'machine.py'), FAKES['machine.py'] + `calls = 0
def time_pulse_us(*args):
    global calls
    calls += 1
    return [7000, -1, 7000, 1200][calls - 1]
`);
    writeFileSync(join(dir, 'main.py'), mainFile(program) + 'import machine; assert machine.calls == 4');
    const retry = execFileSync('python3', ['-c', 'import sys, fake_time; sys.modules["time"] = fake_time; import main'], { cwd: dir, timeout: 5000 });
    expect(retry.toString()).toContain('No echo');
  }
});

it('arm inspection reads angles without writing to the bus', () => {
  const fake = `class SO101FollowerConfig:
    def __init__(self, **kw): pass
class SO101Follower:
    def __init__(self, config): self.bus = self
    def connect(self): pass
    def get_observation(self):
        print("read")
        raise SystemExit
`;
  const code = ADAPTERS.arm.code.replace(/^from lerobot.*$/m, fake);
  expect(execFileSync('python3', ['-c', code]).toString().trim()).toBe('read');
});

it('checks arm limits and runs positional moves on the adapter', () => {
  for (const args of ['gripper=60', 'wrist=100', '0,90,0,0,0,60', 'base=-106']) {
    expect(lacking('arm', 'robot.move(' + args + ')').length).toBeGreaterThan(0);
  }
  expect(lacking('arm', 'robot.open(60)')).toContain('open() takes no values');
  expect(lacking('arm', 'move = robot.move\nmove(gripper=60)').length).toBeGreaterThan(0);
  const program = 'robot.move(0,90,0, wrist=-45)';
  expect(lacking('arm', program)).toEqual([]);
  const fake = `class SO101FollowerConfig:
    def __init__(self, **kw): pass
class SO101Follower:
    def __init__(self, config): pass
    def connect(self): pass
    def get_observation(self): return {j + ".pos": 0 for j, _, _ in JOINTS.values()}
    def send_action(self, targets): self.last = targets
`;
  const code = ADAPTERS.arm.code.replace(/^from lerobot.*$/m, fake);
  execFileSync('python3', ['-c', `__name__ = "robot"
${code}
clock.sleep = lambda t: None
${program}
assert robot.arm.last["wrist_flex.pos"] == -45`]);
});

it('separates missing commands from corrections in the export panel', () => {
  const html = renderToStaticMarkup(createElement(Export, { id: 'rover', code: 'robot.line()\nrobot.volts()\nrobot.distance("left")' }));
  expect(html).toContain('The real robot does not have line() and volts() yet.');
  expect(html).toContain('Use distance() to look straight ahead.');
});
