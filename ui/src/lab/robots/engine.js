/** MuJoCo, the physics engine that robotics research uses, inside the browser. Nothing here knows about React or three. */

let loading;
/** The engine is 6 MB, so it is only fetched when a robot is opened. */
export function loadEngine() {
  loading ||= Promise.all([import('@mujoco/mujoco'), import('@mujoco/mujoco/mujoco.wasm?url')])
    .then(([m, wasm]) => m.default({ locateFile: () => wasm.default }))
    .catch((e) => { loading = null; throw e; });
  return loading;
}

const JOINT = 3; // mjOBJ_JOINT
const OBJ = { body: 1, joint: JOINT, geom: 5, site: 6, actuator: 19, sensor: 20 };
const TYPES = ['plane', 'heightfield', 'sphere', 'capsule', 'ellipsoid', 'cylinder', 'box', 'mesh'];

export class World {
  /** files: { name: Uint8Array } for the meshes the XML names. */
  constructor(mj, xml, files = {}) {
    this.mj = mj;
    this.vfs = new mj.MjVFS();
    try {
      Object.entries(files).forEach(([name, bytes]) => this.vfs.addBuffer(name, bytes));
      this.model = mj.MjModel.from_xml_string(xml, this.vfs);
      if (!this.model) throw new Error('This robot model could not be read.');
    } catch (e) { this.vfs.delete(); throw new Error(explain(e, mj)); }
    this.data = new mj.MjData(this.model);
    this.names = {};
    mj.mj_forward(this.model, this.data);
    this.dt = this.model.opt.timestep;
    this.hooks = [];
  }

  free() { if (!this.data) return; [this.hit, this.side, this.push, this.data].forEach((x) => x?.delete()); this.model.delete(); this.vfs.delete(); this.data = null; }

  id(kind, name) {
    const key = `${kind}:${name}`;
    if (!(key in this.names)) this.names[key] = this.mj.mj_name2id(this.model, OBJ[kind], name);
    return this.names[key];
  }

  name(kind, i) { return this.mj.mj_id2name(this.model, OBJ[kind], i) || ''; }

  get time() { return this.data.time; }

  forward() { this.mj.mj_forward(this.model, this.data); }

  step() { this.mj.mj_step(this.model, this.data); }

  sensor(name) {
    const i = this.id('sensor', name);
    const from = this.model.sensor_adr[i];
    return this.data.sensordata.slice(from, from + this.model.sensor_dim[i]);
  }

  body(name) { const i = this.id('body', name); return this.data.xpos.slice(i * 3, i * 3 + 3); }

  /** Rows of the rotation matrix: the third column is where the body's z axis points. */
  turned(name) { const i = this.id('body', name); return this.data.xmat.slice(i * 9, i * 9 + 9); }

  site(name) { const i = this.id('site', name); return this.data.site_xpos.slice(i * 3, i * 3 + 3); }

  siteTurned(name) { const i = this.id('site', name); return this.data.site_xmat.slice(i * 9, i * 9 + 9); }

  angle(name) { return this.data.qpos[this.model.jnt_qposadr[this.id('joint', name)]]; }

  speed(name) { return this.data.qvel[this.model.jnt_dofadr[this.id('joint', name)]]; }

  force(name) { return this.data.actuator_force[this.id('actuator', name)]; }

  control(name, value) { this.data.ctrl[this.id('actuator', name)] = value; }

  /** Distance to the first thing in a direction, ignoring one body. Infinity when there is nothing. */
  ray(from, to, except = -1) {
    this.hit ||= new this.mj.IntBuffer(1);
    this.side ||= new this.mj.DoubleBuffer(3);
    const d = this.mj.mj_ray(this.model, this.data, Array.from(from), Array.from(to), [1, 1, 0, 1, 0, 0], true, except, this.hit, this.side);
    return d < 0 ? Infinity : d;
  }

  /** Puts a body with a free joint somewhere and stops it. */
  place(name, [x, y, z], quat = [1, 0, 0, 0]) {
    const j = this.model.body_jntadr[this.id('body', name)];
    const q = this.model.jnt_qposadr[j];
    const v = this.model.jnt_dofadr[j];
    [x, y, z, ...quat].forEach((n, i) => { this.data.qpos[q + i] = n; });
    for (let i = 0; i < 6; i += 1) this.data.qvel[v + i] = 0;
  }

  /** Every joint with limits and motor, for panels and for robots people bring along. */
  joints() {
    const m = this.model;
    return Array.from({ length: m.njnt }, (_, i) => i).filter((i) => m.jnt_type[i] >= 2).map((i) => {
      const motor = Array.from({ length: m.nu }, (_, a) => a).find((a) => m.actuator_trntype[a] === 0 && m.actuator_trnid[a * 2] === i);
      return {
        id: i, name: this.name('joint', i) || `joint ${i + 1}`, slides: m.jnt_type[i] === 2, limited: !!m.jnt_limited[i], from: m.jnt_range[i * 2], to: m.jnt_range[i * 2 + 1],
        q: m.jnt_qposadr[i], v: m.jnt_dofadr[i], motor: motor ?? null, strength: motor !== undefined && m.actuator_forcelimited[motor] ? m.actuator_forcerange[motor * 2 + 1] : null,
      };
    });
  }

  /** What to draw: shapes with their body, in the engine's own order. */
  shapes() {
    const m = this.model;
    return Array.from({ length: m.ngeom }, (_, i) => {
      const material = m.geom_matid[i];
      const colour = material >= 0 ? m.mat_rgba.slice(material * 4, material * 4 + 4) : m.geom_rgba.slice(i * 4, i * 4 + 4);
      const mesh = m.geom_type[i] === 7 ? this.mesh(m.geom_dataid[i]) : null;
      return { id: i, name: this.name('geom', i), body: m.geom_bodyid[i], bodyName: this.name('body', m.geom_bodyid[i]), type: TYPES[m.geom_type[i]], size: m.geom_size.slice(i * 3, i * 3 + 3), colour: Array.from(colour), group: m.geom_group[i], solid: m.geom_contype[i] > 0 || m.geom_conaffinity[i] > 0, mesh };
    });
  }

  mesh(i) {
    const m = this.model;
    const from = m.mesh_vertadr[i] * 3;
    const face = m.mesh_faceadr[i] * 3;
    return { id: i, points: m.mesh_vert.slice(from, from + m.mesh_vertnum[i] * 3), index: m.mesh_face.slice(face, face + m.mesh_facenum[i] * 3) };
  }

  /** Where things touch and how hard, in newton. */
  contacts() {
    const list = this.data.contact;
    const out = [];
    this.push ||= new this.mj.DoubleBuffer(6);
    for (let i = 0; i < this.data.ncon; i += 1) {
      const c = list.get(i);
      this.mj.mj_contactForce(this.model, this.data, i, this.push);
      const f = this.push.GetView();
      const g = c.geom;
      out.push({ at: Array.from(c.pos), normal: Array.from(c.frame).slice(0, 3), force: Math.hypot(f[0], f[1], f[2]), a: g[0], b: g[1] });
      c.delete();
    }
    list.delete();
    return out;
  }

  touching(first, second) {
    const m = this.model;
    const [a, b] = [this.id('body', first), this.id('body', second)];
    return this.contacts().some((c) => { const [x, y] = [m.geom_bodyid[c.a], m.geom_bodyid[c.b]]; return (x === a && y === b) || (x === b && y === a); });
  }

  mass() { let sum = 0; for (let i = 1; i < this.model.nbody; i += 1) sum += this.model.body_mass[i]; return sum; }
}

/** The engine's messages, in words for people. */
function explain(e, mj) {
  let text = typeof e === 'number' ? mj.getExceptionMessage?.(e)?.[1] || String(e) : e?.message || String(e);
  text = text.replace(/^(XML )?Error: ?/i, '').trim();
  const missing = text.match(/(?:opening|open) file '?([^'\n]+)'?/i);
  if (missing) return `The file ${missing[1]} is missing. Add it together with the robot model.`;
  if (/mass and inertia of moving bodies/i.test(text)) return `A moving part has no mass or inertia, so it could not be simulated. ${text}`;
  return text;
}
