/** One robot in one place with one program: physics, control and code advance together here. */
import { World } from './engine';
import { asNumber, CodeError, inputs, run, show, Thing } from './lang';
import { MACHINES } from './machines';

const files = new Map();
/** The model files of a robot, fetched once. */
export function fetchRobot(folder) {
  if (!folder) return Promise.resolve({ xml: '', meshes: {} });
  if (!files.has(folder)) {
    const get = async (name) => { const r = await fetch(`/robots/${folder}/${name}`); if (!r.ok) throw new Error('The robot model could not be loaded. Check your connection and try again.'); return r; };
    files.set(folder, (async () => {
      const [xml, names] = await Promise.all([get('robot.xml').then((r) => r.text()), get('files.json').then((r) => r.json())]);
      return { xml, meshes: Object.fromEntries(await Promise.all(names.map(async (n) => [n, new Uint8Array(await (await get(n)).arrayBuffer())]))) };
    })().catch((e) => { files.delete(folder); throw e; }));
  }
  return files.get(folder);
}

let count = 0;
export class Runner {
  /** options: { place, fault, model } */
  constructor(mj, id, source, options = {}) {
    count += 1;
    this.serial = count;
    this.spec = MACHINES[id];
    this.id = id;
    this.world = new World(mj, this.spec.build(source.xml, options.place || this.spec.places[0], options.model), source.meshes);
    this.machine = new this.spec.Machine(this.world, options);
    this.program = null;
    this.status = 'ready'; // ready, running, paused, done, failed
    this.line = 0;
    this.vars = [];
    this.error = null;
    this.said = [];
    this.curves = new Map(); // what plot() draws
    this.used = new Set();
    this.tasks = [];
    this.met = new Set();
    this.left = 0;
    this.seen = { tilt: 0, top: 0, near: Infinity };
    this.first = this.machine.state();
    this.held = id === 'balancer'; // falls at once, so time only starts with the program
  }

  free() { this.machine.free?.(); this.world.free(); }

  get time() { return this.world.time; }

  get canStop() {
    return this.status === 'running' || this.status === 'paused' || this.machine.on || this.world.data.qvel.some((v) => Math.abs(v) > 0.05);
  }

  start(code) {
    const { world, machine } = this;
    const members = Object.fromEntries(Object.entries(machine.members()).map(([name, f]) => [name, (...a) => { this.used.add(name); return f(...a); }]));
    const robot = new Thing('robot', members);
    const wait = (...a) => { const to = world.time + Math.min(600, Math.max(0, asNumber(inputs(a, ['seconds']).seconds, 'seconds'))); return { done: () => world.time >= to - 1e-9 }; };
    const from = world.time;
    const time = () => Number((world.time - from).toFixed(3));
    const print = (...a) => { this.say(a.map((x) => show(x)).join(' ')); };
    const plot = (...a) => { const i = inputs(a, ['name', 'value']); const v = asNumber(i.value, 'value'); const list = this.curves.get(i.name) || []; if (!this.curves.has(i.name)) { if (this.curves.size >= 4) throw new Error('plot() can draw 4 curves.'); this.curves.set(i.name, list); } list.push([world.time - from, v]); if (list.length > 3000) list.splice(0, 500); };
    this.error = null;
    this.said = [];
    this.curves = new Map();
    this.waiting = null;
    this.held = false;
    this.started = from;
    this.end = null;
    try {
      this.program = run(code, { robot, wait, time, print, plot }, { time: new Thing('time', { sleep: wait, time, monotonic: time }), robot: new Thing('robot', { robot, wait, time, plot }) });
      this.status = 'running';
      this.proceed(1); // a mistake in the text shows at once
    } catch (e) { this.fail(e); }
  }

  say(text) { this.said.push({ time: this.world.time - (this.started || 0), text }); if (this.said.length > 400) this.said.splice(0, 100); }

  fail(e) {
    this.program = null;
    this.status = 'failed';
    this.recordEnd();
    this.error = { line: e instanceof CodeError ? e.line : this.line, message: e.message };
    this.machine.halt();
  }

  recordEnd(stopped = false) {
    this.end = { state: this.machine.state(), seconds: this.time - this.started, stopped };
  }

  stop() {
    if (this.program) this.recordEnd(true);
    this.program = null; this.waiting = null;
    if (this.status !== 'ready' && !this.error) this.status = 'done';
    this.machine.halt();
  }

  /** Lets the program go on until it has to wait, at most `most` statements. True when it did something. */
  proceed(most) {
    for (let i = 0; i < most && this.program;) {
      if (this.waiting && !this.waiting.done()) return;
      const next = this.program.next();
      if (next.done) {
        this.program = null;
        this.waiting = null;
        this.status = 'done';
        this.recordEnd();
        if (this.id !== 'drone') this.machine.halt();
        this.look();
        return;
      }
      i += next.value.cost ?? 1;
      this.waiting = next.value.wait || null;
      this.line = next.value.line;
      if (next.value.vars) this.vars = next.value.vars;
      if (this.pauseAt && !next.value.wait && next.value.line) { this.pauseAt = false; this.status = 'paused'; return; }
    }
  }

  /** One statement, then pause. A command that takes time is carried out in full. */
  step() { this.pauseAt = true; this.status = 'running'; }

  tick() {
    try { if (this.program && this.status === 'running') this.proceed(120); } catch (e) { this.fail(e); }
    const ended = this.id === 'balancer' && this.status === 'done';
    this.machine.tick(ended);
    this.world.step();
    this.steps = (this.steps || 0) + 1;
    if (!ended && this.steps % 25 === 0) this.look();
  }

  look() {
    const s = this.machine.state();
    this.seen.tilt = Math.max(this.seen.tilt, Math.abs(s.tilt ?? Math.max(Math.abs(s.roll || 0), Math.abs(s.pitch || 0))));
    this.seen.top = Math.max(this.seen.top, s.z ?? 0);
    this.previous = this.now || this.first;
    this.now = s;
    if (this.program || this.status === 'done') this.tasks.forEach((t, i) => { if (!this.met.has(i) && (i === 0 || !t.after || this.met.has(i - 1)) && t.check(this.context(s))) this.met.add(i); });
  }

  context(s) { return { s, first: this.first, time: this.world.time - (this.started || 0), over: this.status === 'done', used: this.used, seen: this.seen, said: this.said.map((x) => x.text), curves: this.curves, world: this.world, machine: this.machine, runner: this }; }

  /** Real time dt goes by. Slow computers get slow motion instead of a frozen page. */
  advance(dt, speed = 1) {
    if (this.status === 'paused' || this.held) return;
    this.left = Math.min(this.left + dt * speed, 0.1 * Math.max(1, speed));
    const until = performance.now() + 24;
    while (this.left >= this.world.dt) {
      this.tick();
      this.left -= this.world.dt;
      if (this.status === 'paused') { this.left = 0; break; }
      if (performance.now() > until) { this.left = 0; break; }
    }
  }
}
