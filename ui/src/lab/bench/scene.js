import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import { INK, metal, plastic, glass } from '../Stage';
import { boards, pinName } from './boards';
import { catalog, terminals, endpoint } from './circuit';

const { PI } = Math;
const vec = (...xyz) => new THREE.Vector3(...xyz);
const white = '#f2f1e9', black = '#171a21';
const pitch = 2.54;
export function wireColor([a, b], i) {
  if ([a, b].some(k => k.endsWith('.GND') || k === 'supply.-')) return '#465472';
  if ([a, b].some(k => k.endsWith('.V') || k === 'supply.+')) return INK.red;
  return [INK.yellow, INK.green, '#aa74ef', INK.blue, INK.accent][i % 5];
}
function group(root, x, y, z) {
  const g = new THREE.Group();
  root.add(g);
  g.position.set(x, y, z);
  return g;
}
function mesh(root, geometry, material, x, y, z) {
  const m = new THREE.Mesh(geometry, typeof material === 'string' ? plastic(material) : material);
  root.add(m);
  m.position.set(x, y, z);
  return m;
}
const box = (root, mat, w, h, d, x, y, z, radius = 0) =>
  mesh(root, radius ? new RoundedBoxGeometry(w, h, d, 2, radius) : new THREE.BoxGeometry(w, h, d), mat, x, y, z);
const cyl = (root, mat, r, h, x, y, z) => mesh(root, new THREE.CylinderGeometry(r, r, h, 32), mat, x, y, z);
const tube = (root, mat, points, r) => mesh(root, new THREE.TubeGeometry(new THREE.CatmullRomCurve3(points), 32, r, 8), mat, 0, 0, 0);
function batch(root, geometry, material, positions) {
  const m = new THREE.InstancedMesh(geometry, material, positions.length);
  positions.forEach((p, i) => m.setMatrixAt(i, new THREE.Matrix4().makeTranslation(...p)));
  root.add(m);
  return m;
}

// Print the legends directly on the substrate. Local scene dimensions are millimetres.
function print(root, w, d, y, draw) {
  const canvas = document.createElement('canvas');
  canvas.width = w * 16; canvas.height = d * 16;
  const ctx = canvas.getContext('2d');
  ctx.translate(canvas.width / 2, canvas.height / 2);
  ctx.scale(16, 16);
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  const text = (s, x, z, size, color = white) => {
    ctx.fillStyle = color; ctx.font = 'bold ' + size + 'px sans-serif'; ctx.fillText(s, x, z);
  };
  draw(ctx, text);
  const map = new THREE.CanvasTexture(canvas);
  map.colorSpace = THREE.SRGBColorSpace;
  map.anisotropy = 4;
  const plane = mesh(root, new THREE.PlaneGeometry(w, d), plastic(white, { map, transparent: true, depthWrite: false }), 0, y, 0);
  plane.rotation.x = -PI / 2;
}

function breadboard(root) {
  box(root, '#e5e4dd', 83, 8, 55, 0, 4, 0, .85);
  box(root, '#9c9d9d', 81, .1, 2.8, 0, 8, 0);
  const holes = [];
  for (const side of [-1, 1]) {
    for (let row = 0; row < 5; row++) for (let i = 0; i < 30; i++)
      holes.push([(i - 14.5) * pitch, 8.06, side * (row + 1.5) * pitch]);
    for (let row = 0; row < 2; row++) for (let i = 0; i < 25; i++)
      holes.push([(i + Math.floor(i / 5) - 14) * pitch, 8.06, side * (20.8 + row * pitch)]);
    box(root, '#c4c3bb', 82, .15, .45, 0, 8, 17.8 * side);
  }
  batch(root, new THREE.BoxGeometry(1.5, .12, 1.5), plastic('#858889'), holes);
  batch(root, new THREE.BoxGeometry(1.04, .18, 1.04), plastic('#24252b'), holes);
  print(root, 83, 55, 8.12, (ctx, text) => {
    for (const side of [-1, 1]) {
      for (const sign of [-1, 1]) {
        ctx.fillStyle = sign > 0 ? '#d93533' : '#1b6db5';
        ctx.fillRect(-37.8, side * (22.1 + sign * 3.7), 75.6, .38);
        for (const x of [-39, 39]) text(sign > 0 ? '+' : '−', x, side * (22.1 + sign * 1.27), 2.4, ctx.fillStyle);
      }
      for (let i = 0; i < 30; i++) if (!i || i % 5 === 4) text(i + 1, (i - 14.5) * pitch, side * 16.3, 1.35, '#5b626a');
      for (let j = 0; j < 5; j++) for (const x of [-39.5, 39.5])
        text('abcdefghij'[side === 1 ? 4 - j : 5 + j], x, side * (1.5 + j) * pitch, 1.55, '#505863');
    }
  });
}

function controller(root, board, terminal) {
  const uno = board === boards.uno, w = uno ? 69 : 55, d = uno ? 53 : 28;
  const pcb = uno ? '#087a91' : '#17342f';
  box(root, pcb, w, 1.6, d, 0, 3, 0, .7);
  const pins = [];
  const row = (names, right, z) => names.forEach((n, i) => {
    const x = right - i * pitch;
    pins.push([String(n), x, z]);
    const key = n === null ? null : 'board.' + n;
    const g = group(root, x, 3.8, z);
    box(g, black, 2.5, 8, 2.52, 0, 4, 0, .15);
    box(g, metal(INK.gold), 1.52, .15, 1.52, 0, 8, 0);
    box(g, '#121217', 1.12, .16, 1.12, 0, 8.04, 0);
    if (key) terminal(g, key, 8.2);
  });
  if (uno) {
    row([0, 1, 2, 3, 4, 5, 6, 7], 30, -24);
    row([8, 9, 10, 11, 12, 13, null, null, null, null], 8.2, -24);
    row([19, 18, 17, 16, 15, 14], 30, 24);
    row([null, 'GND', null, 'V', null, null, null, null], 12, 24);
    box(root, black, 37, 3, 11, 11, 5.3, 9, .5);
    box(root, '#27282b', 35.5, 3, 8, 11, 8, 9, .5);
    const legs = [];
    for (let i = 0; i < 14; i++) for (const z of [4.5, 13.5]) legs.push([11 + (i - 6.5) * pitch, 7, z]);
    batch(root, new THREE.BoxGeometry(.8, 3.2, 1), metal(), legs);
    const chip = group(root, 11, 9.55, 9);
    print(chip, 35, 7, 0, (_, text) => text('ATMEGA328P    •    PU', 0, 0, 1.8, '#ccccbd'));
    box(root, black, 14, 11, 9, -29, 9, 17, .8);
    cyl(root, black, 4.5, 14, -29, 10.5, 17).rotation.z = PI / 2;
    cyl(root, metal(), 3.2, .2, -36, 10.5, 17).rotation.z = PI / 2;
    cyl(root, black, 2.65, .25, -36.1, 10.5, 17).rotation.z = PI / 2;
    for (const z of [8, 15]) {
      cyl(root, '#323740', 3.1, 7, -16, 7.3, z);
      cyl(root, metal(), 3.05, .5, -16, 11, z);
    }
    box(root, metal(), 9, 3.4, 3.5, -14, 5.5, -4, 1.5);
    box(root, black, 7, 1.4, 7, -16, 4.55, -14, .3).rotation.y = PI / 4;
    box(root, metal(), 6, 2.4, 6, -29, 5, -22, .25);
    cyl(root, INK.red, 1.85, 1.5, -29, 6.7, -22);
  } else {
    row([23, 22, 1, 3, 21, 19, 18, 5, 17, 16, 4, 0, 2, 15, 8, 7, 6, 'GND'], 21.6, -12);
    row(['V', null, 36, 39, 34, 35, 32, 33, 25, 26, 27, 14, 12, 13, 9, 10, 11], 21.6, 12);
    box(root, metal('#c4c5c0'), 18, 3.5, 17, 11, 5.6, 0, .5);
    const can = group(root, 11, 7.4, 0);
    print(can, 18, 17, 0, (_, text) => text('ESP32', 0, 0, 3.4, '#333535'));
    box(root, black, 5, 1.5, 5, -12, 4.6, 0).rotation.y = PI / 4;
    for (let i = 0; i < 6; i++) box(root, metal(INK.gold), 4, .2, .4, 24, 3.9, i * 2 - 5);
  }
  const usb = group(root, -w / 2 + (uno ? 3 : 0), 3.8, uno ? -10 : 0);
  box(usb, metal('#bfc3c9'), uno ? 16 : 7, uno ? 11 : 3, uno ? 12 : 8, 0, uno ? 5.5 : 1.5, 0, .6);
  box(usb, black, .3, uno ? 8 : 1.8, uno ? 10 : 6.6, uno ? -8 : -3.5, uno ? 5.5 : 1.5, 0);
  box(usb, white, .4, uno ? 3 : .6, uno ? 6 : 5, uno ? -8 : -3.5, uno ? 5 : 1.4, 0);
  for (const z of [-1, 1]) for (const x of [-1, 1]) {
    const u = x * (w / 2 - 4), v = z * (d / 2 - 8);
    cyl(root, metal(), 1.9, .2, u, 3.9, v);
    cyl(root, black, 1.22, .3, u, 3.95, v);
    cyl(root, black, 1.8, 2.2, u, 1.1, v);
  }
  for (let i = 0; i < 8; i++) {
    const x = uno ? 24 : -5;
    box(root, metal(), 3.3, .65, 1.3, x, 4.2, i * 2.1 - 16 + (uno ? 0 : 8));
    box(root, i % 3 ? black : '#d5b082', 2.1, .7, 1.35, x, 4.25, i * 2.1 - 16 + (uno ? 0 : 8));
  }
  print(root, w, d, 3.92, (ctx, text) => {
    ctx.strokeStyle = uno ? '#26889b' : '#265149'; ctx.lineWidth = .22;
    for (const [n, x, z] of pins) {
      ctx.beginPath(); ctx.moveTo(x, z); ctx.lineTo(x, z * .72); ctx.lineTo(x * .7, z * .43); ctx.lineTo(x * .7, 0); ctx.stroke();
      if (n !== 'null') text(n === 'V' ? board.volts + 'V' : n === 'GND' ? 'G' : pinName(board, +n), x, z - Math.sign(z) * 2.85, 1.45);
    }
    if (uno) {
      text('UNO', 6, -7, 8.6); text('DIGITAL    ~ PWM', 6, -18, 1.75);
      text('POWER', 3, 18.6, 1.7); text('ANALOG IN', 24, 18.6, 1.7);
      text('R3', 17.5, -8, 2.3);
    }
  });
}

const dimensions = { led: [12, 12], resistor: [22, 9], diode: [22, 9], button: [13, 13], pot: [18, 18], ldr: [12, 12],
  capacitor: [12, 12], buzzer: [18, 18], motor: [34, 24], servo: [30, 20], bridge: [28, 22], supply: [28, 18], sonar: [48, 25] };

function place(parts) {
  const rows = [];
  for (const p of parts) {
    const [w, d] = dimensions[p.type];
    let row = rows.find(r => r.width + w <= 78);
    if (!row) { row = { width: 0, depth: 0, items: [] }; rows.push(row); }
    row.items.push({ p, x: row.width + w / 2 });
    row.width += w; row.depth = Math.max(row.depth, d);
  }
  let z = -rows.reduce((sum, row) => sum + row.depth, 0) / 2;
  return rows.flatMap(row => {
    const y = z + row.depth / 2;
    z += row.depth;
    return row.items.map(({ p, x }) => ({ p, x: x - row.width / 2, z: y }));
  });
}

function component(root, p, terminal) {
  const { type, id } = p;
  const [w, d] = dimensions[type];
  const keys = terminals(type);
  const span = type === 'led' ? 5.08 : w - 5;
  const side = ['resistor', 'diode', 'led', 'capacitor', 'ldr', 'button'].includes(type);
  keys.forEach((t, i) => {
    const x = (i / (keys.length - 1) - .5) * span, z = side ? 0 : d / 2 - 1;
    const g = group(root, x, 0, z);
    cyl(g, metal(), .36, 4, 0, 2, 0);
    cyl(g, metal(INK.gold), 1.12, .9, 0, 1, 0);
    terminal(g, id + '.' + t, 1.6);
    if (!side) box(root, metal(), .65, .65, 4, x, 3.7, z - 2);
  });
  if (type === 'led') {
    for (const i of [-1, 1]) tube(root, metal(), [vec(i * 2.54, 3, 0), vec(i * 1.2, 5, 0), vec(i * 1.2, 8, 0)], .34);
    const lens = glass('#e02127', .76);
    const profile = [[0, 5], [3, 5], [3, 6], [2.55, 6], [2.55, 10], [2.4, 10.9], [1.85, 11.8], [1, 12.35], [0, 12.55]];
    mesh(root, new THREE.LatheGeometry(profile.map(v => new THREE.Vector2(...v)), 40), lens, 0, 0, 0);
    const core = cyl(root, '#aa1620', 1.55, 1.8, 0, 8.6, 0);
    return r => {
      const light = r.dead ? 0 : Math.max(0, r.current / .02);
      lens.color.set(r.dead ? '#392c2c' : '#e02127');
      lens.emissive.set('#ff1010'); lens.emissiveIntensity = light * 3;
      core.material.emissive.set('#ff4015'); core.material.emissiveIntensity = light * 7;
    };
  }
  if (type === 'resistor' || type === 'diode') {
    for (const i of [-1, 1]) tube(root, metal(), [vec(i * span / 2, 2, 0), vec(i * 7.8, 4.4, 0), vec(i * 3, 4.5, 0)], .33);
    const g = group(root, 0, 4.5, 0);
    g.rotation.z = -PI / 2;
    const diode = type === 'diode';
    const shape = [[0, -4], [1.2, -4], [1.55, -3.6], [1.55, -2.6], [1.35, -2], [1.35, 2], [1.55, 2.6], [1.55, 3.6], [1.2, 4], [0, 4]];
    mesh(g, new THREE.LatheGeometry(shape.map(v => new THREE.Vector2(...v)), 24), diode ? black : '#d7b68e', 0, 0, 0);
    const colors = ['#161616', '#7a3922', '#b52020', '#f68625', '#efc536', '#328b46', '#2975b1', '#813695', '#838383', white];
    const exp = Math.floor(Math.log10(p.ohms)) - 1;
    const digits = Math.round(p.ohms / 10 ** exp);
    if (diode) cyl(g, metal(), 1.58, .7, 0, 3, 0);
    else [colors[Math.floor(digits / 10)], colors[digits % 10], colors[exp], INK.gold].forEach((col, i) =>
      cyl(g, col, i === 0 || i === 3 ? 1.58 : 1.39, .65, 0, [-3, -1.4, .2, 3][i], 0));
  }
  if (type === 'button') {
    box(root, black, 7, 4, 7, 0, 3.5, 0, .5);
    box(root, metal(), 7.1, .7, 7.1, 0, 5.5, 0, .3);
    for (const x of [-2.6, 2.6]) for (const z of [-2.6, 2.6]) cyl(root, black, .48, .35, x, 6, z);
    const cap = cyl(root, INK.red, 2.25, 2.6, 0, 7, 0);
    return (_, setting) => { cap.position.y = setting.pressed ? 5.9 : 7; };
  }
  if (type === 'pot') {
    cyl(root, metal(), 6.5, 5, 0, 4, 0);
    const knob = group(root, 0, 10, 0);
    cyl(knob, '#28529d', 5.7, 7, 0, 0, 0);
    cyl(knob, '#326cc8', 5.3, .4, 0, 3.55, 0);
    box(knob, white, .9, .3, 4.1, 0, 3.85, -3);
    return (_, setting) => { knob.rotation.y = (.5 - setting.position) * 1.5 * PI; };
  }
  if (type === 'ldr') {
    cyl(root, '#c0783a', 4, 1.5, 0, 4, 0);
    cyl(root, '#eed89a', 3.7, .2, 0, 4.8, 0);
    for (let i = -2; i <= 2; i++) {
      box(root, '#863427', 4.8, .2, .4, 0, 5, i);
      if (i < 2) box(root, '#863427', .4, .2, 1.3, i % 2 ? 2.3 : -2.3, 5, i + .5);
    }
  }
  if (type === 'buzzer' || type === 'capacitor') {
    const cap = type === 'capacitor';
    cyl(root, cap ? '#24517a' : black, cap ? 4 : 6.5, 9, 0, 6, 0);
    cyl(root, cap ? metal() : '#080808', cap ? 3.6 : 1.8, .2, 0, 10.6, 0);
    if (cap) for (const a of [-1, 1]) box(root, black, .2, .15, 5, 0, 10.75, 0).rotation.y = a * PI / 4;
    else {
      const ring = mesh(root, new THREE.TorusGeometry(5, .35, 8, 36), INK.yellow, 0, 10.8, 0);
      ring.rotation.x = PI / 2;
      return r => { ring.visible = !!r.hz; };
    }
  }
  if (type === 'sonar') {
    box(root, '#19569b', 45, 1.6, 20, 0, 3, 0, .6);
    for (const x of [-13, 13]) {
      cyl(root, metal(), 8, 12, x, 10, 0);
      cyl(root, black, 7, .3, x, 16.1, 0);
      for (let i = -5; i <= 5; i++) box(root, metal('#636568'), .32, .2, 2 * Math.sqrt(44 - i * i), x + i, 16.35, 0);
    }
    box(root, metal(), 5, 3, 8, 0, 5, 0, 1.2);
    const target = box(root, glass('#87c9f3', .3), 34, 1, 17, 0, 25, 0, .45);
    return (_, setting) => { target.position.y = 19 + setting.distance * 6; };
  }
  if (type === 'bridge') {
    box(root, '#ae272d', 26, 2, 18, 0, 2.8, 0, .5);
    box(root, black, 14, 5, 9, 0, 6, -2);
    for (let i = -3; i <= 3; i++) box(root, metal('#535963'), 1, 6, 9, i * 2, 10, -2);
    for (const x of [-10, 10]) box(root, INK.blue, 5, 6, 13, x, 6, 0);
  }
  if (type === 'supply') {
    box(root, '#353841', 26, 8, 13, 0, 5, 0, 1.2);
    for (const x of [-10, 10]) cyl(root, x < 0 ? INK.red : black, 2, 2, x, 9, 2);
    print(root, 16, 8, 9.1, (_, text) => text('DC', 0, 0, 3.8));
  }
  if (type === 'motor') {
    cyl(root, metal(), 10, 23, -3, 10, 0).rotation.z = PI / 2;
    cyl(root, black, 9.7, 3, -14.5, 10, 0).rotation.z = PI / 2;
    cyl(root, metal(), 1.4, 8, 12, 10, 0).rotation.z = PI / 2;
    const shaft = group(root, 14, 10, 0);
    box(shaft, INK.yellow, 2, 18, 3, 0, 0, 0, .8);
    box(shaft, INK.red, 2.2, 3, 3.2, 0, 7, 0);
    return (r, _, calm) => { if (!calm) shaft.rotation.x = r.angle; };
  }
  if (type === 'servo') {
    box(root, '#164eac', 23, 21, 12, 0, 11, 0, 1);
    box(root, '#286ac7', 29, 1.6, 12, 0, 16, 0, .5);
    cyl(root, '#275ba0', 5.5, 4, -5, 23, 0);
    const horn = group(root, -5, 26, 0);
    cyl(horn, white, 3, 2.4, 0, 0, 0);
    box(horn, white, 17, 1.5, 3.5, 6, 0, 0, .5);
    for (let i = 1; i < 5; i++) cyl(horn, black, .53, .25, i * 3, .8, 0);
    return (r, _, calm) => { if (!calm) horn.rotation.y = r.angle * PI / 180; };
  }
}

export function buildBench(stage, live) {
  const { config } = live.current;
  const { parts, wires } = config, board = boards[config.board];
  const root = group(stage.scene, 0, 0, 0);
  const anchors = new Map(), models = [], dots = [];
  const terminal = (g, key, height) => {
    const tip = group(g, 0, height, 0);
    anchors.set(key, tip);
    stage.pick(g, key);
  };
  controller(group(root, -44, 0, 0), board, terminal);
  const locations = place(parts);
  const depth = Math.max(25, ...locations.map(({ z, p }) => Math.abs(z) + dimensions[p.type][1] / 2));
  const sheets = Math.ceil(depth * 2 / 55);
  for (let i = 0; i < sheets; i++) breadboard(group(root, 42, 0, (i - (sheets - 1) / 2) * 56));
  for (const { p, x, z } of locations) {
    const g = group(root, x + 42, 8.3, z);
    stage.pick(g, p.id);
    const update = component(g, p, terminal);
    const height = new THREE.Box3().setFromObject(g).max.y - 8;
    const label = stage.label(g, catalog[p.type][0], { id: p.id, offset: [0, (height + 9) * .06, 0] });
    models.push({ id: p.id, label, update });
  }
  const spot = group(root, 0, 0, 0);
  const active = stage.label(spot, '', { offset: [0, .72, 0] });
  const marker = mesh(spot, new THREE.TorusGeometry(2, .45, 8, 24), INK.accent, 0, 1, 0);
  marker.rotation.x = PI / 2;
  wires.forEach((wire, i) => {
    const [a, b] = wire.map(k => anchors.get(k));
    if (!a || !b) return;
    const [u, v] = [a, b].map(o => o.getWorldPosition(vec()));
    const h = Math.max(u.y, v.y) + Math.min(25, 8 + u.distanceTo(v) * .15) + (i % 4) * 2;
    const bend = (t, y) => u.clone().lerp(v, t).setY(y);
    const middle = bend(.5, h - 3);
    middle.z += (i % 3 - 1) * 5;
    const path = new THREE.CatmullRomCurve3([u, bend(.01, u.y + 5), bend(.18, h), middle, bend(.82, h), bend(.99, v.y + 5), v]);
    const wireMesh = mesh(root, new THREE.TubeGeometry(path, 56, .61, 8), wireColor(wire, i), 0, 0, 0);
    stage.pick(wireMesh, 'wire:' + i);
    for (const g of [a, b]) box(g, black, 1.9, 4, 1.9, 0, 2, 0, .15);
    if (!stage.calm) {
      const dot = mesh(root, new THREE.SphereGeometry(.9, 10, 8), plastic(white, { emissive: white }), 0, 0, 0);
      dots.push({ path, dot, i, t: 0 });
    }
  });
  root.scale.setScalar(.06);
  let aspect = 0, selected = null, view = 'All';
  return { dispose() {
    root.traverse(o => { if (o.isInstancedMesh) o.dispose(); });
  }, tick(dt) {
    const { config: latest, circuit, from, running, wire } = live.current;
    if (latest.board !== config.board || latest.wires.length !== wires.length || latest.parts.length !== models.length) return;
    if (latest.parts.some((p, i) => p.id !== models[i].id)) return;
    if (live.current.view && view !== live.current.view) {
      view = live.current.view;
      const x = view === 'Board' ? -2.64 : 2.52;
      if (view === 'All') stage.look([1.15, 8.6, 6.8], [0, .55, 0]);
      else stage.look([x, 5.65, 2.85], [x, .6, 0]);
      aspect = 0;
    }
    if (aspect !== stage.camera.aspect) {
      aspect = stage.camera.aspect;
      stage.camera.zoom = Math.min(1.16, aspect * (aspect < 1 ? .82 : .59), view === 'Board' ? 1.2 : 1.35 / sheets);
      stage.camera.updateProjectionMatrix();
    }
    const key = from || (wire != null ? 'wire:' + wire : null);
    if (key !== selected) { stage.light(key); selected = key; }
    spot.visible = anchors.has(from);
    active.show(spot.visible);
    if (spot.visible) {
      spot.position.copy(root.worldToLocal(anchors.get(from).getWorldPosition(vec())));
      const voltage = circuit.voltage[from];
      active.text(endpoint(board, from) + (voltage == null ? '' : ' · ' + voltage.toFixed(2) + ' V'));
    }
    models.forEach(({ id, label, update }, i) => {
      label.show(!from && id === latest.focus);
      update?.(circuit.readings[id] || { current: 0, angle: 0 }, latest.parts[i], stage.calm);
    });
    for (const item of dots) {
      const amps = circuit.flows[item.i] || 0;
      item.dot.visible = Math.abs(amps) > 1e-6;
      if (running) item.t = (item.t + dt * Math.sign(amps) * Math.min(2, .35 + Math.abs(amps) * 35) + 1) % 1;
      item.path.getPointAt(item.t, item.dot.position);
    }
  } };
}
