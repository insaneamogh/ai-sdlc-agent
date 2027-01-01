/** One program from the outside world on one simulated robot. The board, the wires and the physics advance together. */
import { createSketch } from '../bench/sketch';
import { World } from '../robots/engine';
import { MACHINES } from '../robots/machines';
import { COURSES } from '../robots/models';
import { along, boardOf, START, WiredArm, WiredRover, Wires } from './wired';

export const placesOf = (machine) => (machine.form === 'arm' ? ['table', 'empty'] : machine.form !== 'rover' ? [] : machine.follows === 'line' ? ['bends', 'corners', 'room', 'empty'] : machine.follows === 'edge' ? ['ring', 'room', 'empty'] : ['room', 'maze', 'wall', 'bends', 'ring', 'empty']);

export function entryLine(program) {
  const line = program.code.split('\n').findIndex(s => /^\s*void\s+(setup|loop)\s*\(/.test(s));
  return line + 1 || program.story[0]?.line || 1;
}

let count = 0;
export class Session {
  /** program: { code, files, machine, chip }. source: the model files of the arm. */
  constructor(mj, program, source, { place, wiring = START, cost = 16, paused = false } = {}) {
    count += 1;
    this.serial = count;
    this.ran = program.code;
    const { machine } = program;
    this.id = machine.form;
    this.place = place || placesOf(machine)[0];
    if (this.id !== 'board') {
      const spec = MACHINES[this.id];
      const four = machine.parts.filter((p) => p.kind === 'motor').length >= 4;
      this.world = new World(mj, spec.build(source?.xml || '', this.place, four ? { driven: 4 } : undefined), source?.meshes || {});
      this.machine = new (this.id === 'arm' ? WiredArm : WiredRover)(this.world);
    }
    this.wires = new Wires(machine, this.machine || null, { place: this.place, wiring, board: boardOf(machine, program.chip, program.code) });
    this.status = paused ? 'paused' : 'ready'; // ready, running, paused, failed
    this.error = null;
    this.left = 0;
    this.trail = [];
    try { this.sketch = createSketch({ code: program.code, files: program.files, circuit: this.wires, chip: program.chip, loose: true, cost }); } catch (e) { this.fail(e); }
    this.time = 0;
  }

  free() { this.machine?.free?.(); this.world?.free(); }

  fail(e) { this.status = 'failed'; this.error = { line: e.line || this.sketch?.line || 0, message: e.message }; Object.values(this.wires.pins).forEach((p) => { if (p.mode === 'output') p.value = 0; if (this.id !== 'arm') { delete p.servo; delete p.pulse; } }); this.wires.ports.clear(); }

  start() { if (this.status !== 'failed') this.status = 'running'; }

  /** 2 ms of everything. False when the board has not got that far yet. */
  tick(until) {
    const to = Math.round((this.time + 0.002) * 1e6);
    if (this.status === 'running') {
      try { while (this.sketch.us < to) { this.sketch.advance(to - this.sketch.us, 400); if (until && performance.now() > until) return false; } } catch (e) { this.fail(e); }
    }
    this.time += 0.002;
    if (this.status === 'failed') this.sketch && (this.sketch.us = to);
    if (!this.world) return true;
    this.wires.apply();
    this.machine.tick();
    this.world.step();
    return true;
  }

  /** One line of the program, with the time it takes. */
  step(code = this.ran) {
    if (code !== this.ran || this.status !== 'paused') return;
    const { line } = this.sketch;
    this.status = 'running';
    const until = performance.now() + 700;
    // The robot catches up before the next command: while a delay() is carried out, it drives as it was told before it.
    try { while (this.sketch.line === line && performance.now() < until) { this.sketch.advance(Math.max(1, Math.round((this.time + 0.002) * 1e6) - this.sketch.us), 1); while (this.time * 1e6 + 2000 <= this.sketch.us) this.move(); } } catch (e) { this.fail(e); return; }
    this.status = 'paused';
  }

  move() { this.time += 0.002; if (this.world) { this.wires.apply(); this.machine.tick(); this.world.step(); } }

  advance(dt, speed = 1) {
    if (this.status !== 'running' && this.status !== 'failed') return;
    this.left = Math.min(this.left + dt * speed, 0.1 * Math.max(1, speed));
    const until = performance.now() + 22;
    while (this.left >= 0.002) {
      if (!this.tick(until)) { this.left = 0; return; }
      this.left -= 0.002;
      if (performance.now() > until) { this.left = 0; return; }
    }
  }

  /** How far a line follower got along its line, and whether it is still there. */
  progress() {
    const line = COURSES[this.place];
    if (!line || !this.machine?.under) return null;
    const [off, at, whole] = along(line, ...this.machine.under(0.05, 0));
    this.gone ??= { last: at, sum: 0 };
    let d = at - this.gone.last;
    if (d > whole / 2) d -= whole; else if (d < -whole / 2) d += whole;
    if (off < 0.08) this.gone.sum += d;
    this.gone.last = at;
    return { off, gone: this.gone.sum, whole };
  }
}

/** The ways the wires may be connected that the code does not tell, the most likely one first. */
export function guesses(machine) {
  const motors = machine.parts.filter((p) => p.kind === 'motor');
  const unsure = motors.some((m) => /^assumed|^because/.test(m.why));
  const flips = motors.length === 2 && !machine.moves.some((m) => m.left === m.right && m.left) ? [{}, { [motors[0].id]: true, [motors[1].id]: true }] : [{}];
  const out = [];
  for (const flip of flips) for (const cross of unsure ? [false, true] : [false]) for (const mirror of machine.parts.filter((p) => p.kind === 'eye').some((e) => e.side) ? [false] : [false, true]) for (const close of machine.parts.filter((p) => p.kind === 'eye').length === 2 ? [false, true] : [false]) for (const dark of [1, 0]) out.push({ ...START, dark, mirror, cross, flip, close });
  return out;
}

const breathe = () => new Promise((resolve) => setTimeout(resolve, 0));

/** Tries the possible wirings for a few seconds each, without drawing, and keeps the one that does the job. */
export async function settle(mj, program, source, { onTry, gone = () => false, seconds = program.machine.follows === 'edge' ? 4 : 9, wiring: selected } = {}) {
  const { machine } = program;
  if (!['line', 'edge'].includes(machine.follows) || machine.form !== 'rover') return { wiring: START, tried: 0 };
  const all = selected ? [selected] : guesses(machine);
  let best = { wiring: all[0], score: -Infinity };
  let moved = false; // a robot that waits for its button tells nothing about its wires
  let tried = 0, timedOut = false;
  for (const wiring of all) {
    if (gone()) break;
    tried += 1;
    onTry?.(tried, all.length);
    await breathe();
    if (gone()) return;
    const s = new Session(mj, program, source, { wiring, cost: 40 });
    let score = 0, complete = false, travelled = false;
    try {
      s.start();
      // Guard against stalled sketches without charging time spent waiting for the browser.
      let remaining = 25000, start = performance.now();
      let from = null;
      while (s.status === 'running' && s.time < 18) {
        const elapsed = performance.now() - start;
        if (elapsed >= remaining) { timedOut = true; break; }
        if (elapsed >= 50) {
          remaining -= elapsed;
          await breathe();
          if (gone()) return;
          start = performance.now();
        }
        if (!s.tick(start + 50)) continue;
        from ??= s.sketch.rounds ? s.time : null;
        const ran = from === null ? 0 : s.time - from;
        const distance = Math.hypot(...s.machine.under(0, 0));
        travelled ||= distance > 0.05;
        moved ||= travelled;
        const p = s.progress();
        if (p ? p.off >= 0.08 : distance >= 0.6) break;
        score = p ? Math.max(score, p.gone) : travelled ? s.time : 0;
        if (p && score < 0.02 && ran > 3) break;
        if (ran >= seconds || (p && p.gone >= p.whole)) {
          complete = s.status === 'running' && travelled;
          break;
        }
      }
      const works = complete && (machine.follows === 'edge' || score > 0.8);
      if (score > best.score || (score === best.score && works)) best = { wiring, score, works };
      if (machine.follows === 'edge' && (works || !travelled)) break;
      // With no motor drive or floor readings, swapping wires cannot start the robot.
      if (!timedOut && !travelled && !s.wires.sawFloor && !s.wires.drove) break;
    } finally { s.free(); }
  }
  if (timedOut && !best.works) return { ...best, tried, works: undefined };
  if (!moved) return { wiring: all[0], tried, still: true, works: false };
  return { ...best, tried };
}
