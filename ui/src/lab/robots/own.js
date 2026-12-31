/** Robots that people bring: URDF or MuJoCo XML with their meshes. */
import { World } from './engine';

const base = (p) => p.replace(/\\/g, '/').split('/').pop();
const MESH = /\.(stl|obj|msh)$/i;

/** Makes a file loadable: finds its meshes by name, and leaves out what is missing instead of failing. Returns { xml, meshes, missing, kind }. */
export function prepare(xml, meshes) {
  const parsed = new DOMParser().parseFromString(xml, 'text/xml');
  const wrong = parsed.querySelector('parsererror');
  if (wrong) { const at = wrong.textContent.match(/line (?:number )?(\d+)/i); throw new Error(`This file is not valid XML${at ? `: the mistake is in or before line ${at[1]}` : ''}. Often a tag is not closed.`); }
  const root = parsed.documentElement;
  if (/^xacro/i.test(root.getAttribute('xmlns:xacro') ? 'xacro' : '') && parsed.getElementsByTagName('*').length && [...parsed.getElementsByTagName('*')].some((e) => e.nodeName.startsWith('xacro:'))) throw new Error('This is a xacro template, not a finished robot. Turn it into a URDF first: ros2 run xacro xacro robot.urdf.xacro > robot.urdf');
  const kind = root.nodeName === 'robot' ? 'urdf' : root.nodeName === 'mujoco' ? 'mjcf' : null;
  if (!kind) throw new Error(`A robot file starts with <robot> (URDF) or <mujoco>, but this one starts with <${root.nodeName}>.`);
  const used = {};
  const missing = new Set();
  const all = Object.entries(meshes).filter(([n]) => MESH.test(n)).map(([n, b]) => [n.replace(/\\/g, '/').toLowerCase().split('/'), b]);
  /** The mesh whose path ends most like the one in the file: visual/base.stl and collision/base.stl are two things. */
  const find = (name) => {
    const want = name.replace(/\\/g, '/').toLowerCase().split('/').reverse();
    let best = null;
    all.forEach(([path, bytes], i) => { const back = [...path].reverse(); let n = 0; while (n < want.length && want[n] === back[n]) n += 1; if (n > (best?.n || 0)) best = { n, i, bytes }; });
    if (!best) { missing.add(base(name)); return null; }
    const flat = `${best.i}_${base(name)}`;
    used[flat] = best.bytes;
    return flat;
  };
  if (kind === 'urdf') {
    [...parsed.getElementsByTagName('mesh')].forEach((m) => { const file = find(m.getAttribute('filename') || ''); if (file) m.setAttribute('filename', file); else { let e = m; while (e.parentNode && !['visual', 'collision'].includes(e.nodeName)) e = e.parentNode; e.remove(); } });
    [...parsed.getElementsByTagName('mujoco')].forEach((m) => m.remove());
    const settings = parsed.createElement('mujoco');
    const compiler = parsed.createElement('compiler');
    Object.entries({ strippath: 'true', discardvisual: 'false', fusestatic: 'false', balanceinertia: 'true', boundmass: '0.0001', boundinertia: '0.0000001' }).forEach(([k, v]) => compiler.setAttribute(k, v));
    settings.append(compiler);
    root.prepend(settings);
  } else {
    if (parsed.getElementsByTagName('include').length) throw new Error('This model includes other files. Open the file that holds the robot itself, or save it as one file with MuJoCo\'s "Save xml".');
    [...parsed.getElementsByTagName('compiler')].forEach((c) => ['meshdir', 'texturedir', 'assetdir'].forEach((a) => c.removeAttribute(a)));
    [...parsed.querySelectorAll('asset > mesh')].forEach((m) => {
      if (!m.getAttribute('file')) return;
      const name = m.getAttribute('name') || base(m.getAttribute('file')).replace(/\.\w+$/, '');
      const file = find(m.getAttribute('file'));
      if (file) { m.setAttribute('file', file); m.setAttribute('name', name); } else { m.remove(); [...parsed.querySelectorAll('geom')].filter((g) => g.getAttribute('mesh') === name).forEach((g) => g.remove()); }
    });
    [...parsed.querySelectorAll('asset > texture, asset > hfield')].filter((t) => t.getAttribute('file')).forEach((t) => { const n = t.getAttribute('name'); t.remove(); [...parsed.querySelectorAll('material')].filter((m) => m.getAttribute('texture') === n).forEach((m) => m.removeAttribute('texture')); });
  }
  const named = (tag) => [...parsed.getElementsByTagName(tag)].filter((e) => e.parentNode === root);
  const children = new Set(named('joint').map((j) => j.getElementsByTagName('child')[0]?.getAttribute('link')));
  const roots = kind === 'urdf' ? named('link').map((l) => l.getAttribute('name')).filter((n) => !children.has(n)) : [];
  return { roots, xml: new XMLSerializer().serializeToString(parsed), meshes: used, missing: [...missing], kind };
}

/** A robot without a program: joints are set by hand, or let go so that gravity takes them. */
export class Own {
  constructor(mj, ready) {
    this.id = 'own';
    this.world = new World(mj, ready.xml, ready.meshes);
    this.roots = ready.roots;
    this.joints = this.world.joints();
    this.loose = false;
    this.held = false;
    const { model, data } = this.world;
    if (this.joints.some((j) => j.motor !== null) && model.nkey) { data.qpos.set(model.key_qpos.slice(0, model.nq)); this.world.forward(); }
    this.start = Array.from(data.qpos);
    const s = model.stat;
    this.middle = [s.center[0], s.center[2], -s.center[1]];
    this.size = Math.max(0.05, s.extent);
    this.left = 0;
  }

  angle(j) { return this.world.data.qpos[j.q]; }

  set(j, value) {
    const { data } = this.world;
    if (this.loose && j.motor !== null) { data.ctrl[j.motor] = value; return; }
    data.qpos[j.q] = value;
    data.qvel[j.v] = 0;
    this.world.forward();
  }

  letGo(on) { this.loose = on; this.joints.forEach((j) => { if (j.motor !== null) this.world.data.ctrl[j.motor] = this.angle(j); }); if (!on) this.world.data.qvel.fill(0); }

  back() { this.world.data.qpos.set(this.start); this.world.data.qvel.fill(0); this.world.forward(); }

  advance(dt) {
    if (!this.loose) return;
    this.left = Math.min(0.05, this.left + dt);
    const until = performance.now() + 20;
    while (this.left >= this.world.dt && performance.now() < until) { this.world.step(); this.left -= this.world.dt; }
    if (!Number.isFinite(this.world.data.qpos[0] ?? 0)) { this.back(); this.loose = false; this.broke = true; }
  }

  free() { this.world.free(); }
}

/** What an engineer checks first in a robot model. */
export function inspect({ world, joints, roots = [] }) {
  const m = world.model;
  const notes = [];
  const say = (kind, title, why) => notes.push({ kind, title, why });
  const moving = Array.from({ length: m.nbody }, (_, i) => i).filter((i) => i > 0 && m.body_jntnum[i] > 0);
  if (roots.length > 1) say('warn', `The robot falls apart into ${roots.length} pieces`, `${roots.join(', ')}: no joint holds these to the rest. A robot has exactly one part without a parent.`);
  const light = moving.filter((i) => m.body_mass[i] < 0.0011);
  if (light.length) say('warn', `${light.length} moving ${light.length === 1 ? 'part has' : 'parts have'} almost no mass`, `${light.slice(0, 4).map((i) => world.name('body', i)).join(', ')}. A simulation gets unstable with them, and gravity compensation will be wrong. Take mass and inertia from CAD.`);
  const free = joints.filter((j) => !j.limited);
  if (free.length) say('warn', `${free.length} ${free.length === 1 ? 'joint has' : 'joints have'} no limits`, `${free.slice(0, 5).map((j) => j.name).join(', ')}. Fine for wheels. For an arm it means that a planner may turn a cable off.`);
  if (joints.length && !joints.some((j) => j.motor !== null)) say('info', 'No motors in this file', 'A URDF never has them. Letting it go shows how it falls when nothing holds it.');
  const mass = world.mass();
  if (mass > 0 && (mass < 0.005 || mass > 5000)) say('warn', `It weighs ${mass.toPrecision(2)} kg`, 'Check the units: kilograms and metres.');
  if (m.stat.extent > 20) say('warn', `It is ${m.stat.extent.toFixed(0)} m large`, 'Its meshes are probably in millimetres. Add scale="0.001 0.001 0.001" to them.');
  if (!notes.length) say('good', 'Nothing unusual', 'Masses, limits and size are plausible.');
  return notes;
}
