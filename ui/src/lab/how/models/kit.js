import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import { metal, plastic, glass, INK } from '../../Stage';
import { turn } from '../physics';

export { THREE, metal, plastic, glass, INK };
export function add(parent, object, x = 0, y = 0, z = 0) {
  parent.add(object);
  object.position.set(x, y, z);
  return object;
}
export const group = (p, ...xyz) => add(p, new THREE.Group(), ...xyz);
export const mesh = (p, geo, mat, ...xyz) => add(p, new THREE.Mesh(geo, mat), ...xyz);
export const box = (p, m, w, h, d, x = 0, y = 0, z = 0, r = 0.025) =>
  mesh(p, r ? new RoundedBoxGeometry(w, h, d, 2, r) : new THREE.BoxGeometry(w, h, d), m, x, y, z);
export function disk(p, m, r, d, ...xyz) {
  const o = mesh(p, new THREE.CylinderGeometry(r, r, d, 48), m, ...xyz);
  o.rotation.x = Math.PI / 2;
  return o;
}
export function extrude(p, m, shape, d, ...xyz) {
  const geo = new THREE.ExtrudeGeometry(shape, { depth: d, bevelSize: 0.009, bevelThickness: 0.009, bevelSegments: 2, curveSegments: 24 });
  return mesh(p, geo.translate(0, 0, -d / 2), m, ...xyz);
}
export function ring(p, m, outer, inner, d, x = 0, y = 0, z = 0, start = 0, end = turn) {
  const shape = new THREE.Shape();
  shape.absarc(0, 0, outer, start, end, false);
  if (end - start === turn) {
    const hole = new THREE.Path();
    hole.absarc(0, 0, inner, 0, turn, true);
    shape.holes.push(hole);
  } else shape.absarc(0, 0, inner, end, start, true);
  return extrude(p, m, shape, d, x, y, z);
}
export function gear(p, m, n, r, d, x = 0, y = 0, z = 0, internal = false) {
  const o = group(p, x, y, z),
    shape = new THREE.Shape(),
    profile = internal ? new THREE.Path() : shape;
  if (internal) shape.absarc(0, 0, r + 0.2, 0, turn);
  for (let i = 0; i < n; i++) {
    for (const [fraction, h] of [
      [-0.5, -1],
      [-0.32, -1],
      [-0.18, 1],
      [0.18, 1],
      [0.32, -1],
    ]) {
      const a = ((i + fraction) * turn) / n,
        l = r * (1 + ((h * 1.75) / n) * (internal ? -1 : 1));
      profile[i === 0 && fraction === -0.5 ? 'moveTo' : 'lineTo'](l * Math.cos(a), l * Math.sin(a));
    }
  }
  profile.closePath();
  if (internal) shape.holes.push(profile);
  else {
    const hole = new THREE.Path();
    hole.absarc(0, 0, r * 0.22, 0, turn, true);
    shape.holes.push(hole);
    if (r > 0.55)
      for (let i = 0; i < 6; i++) {
        const path = new THREE.Path(),
          a = (i * turn) / 6;
        path.absarc(r * 0.58 * Math.cos(a), r * 0.58 * Math.sin(a), 0.15 * r, 0, turn, true);
        shape.holes.push(path);
      }
    disk(o, metal(INK.dark), 0.21 * r, d + 0.08);
    box(o, plastic(INK.accent), r * 0.33, 0.045, 0.025, r * 0.53, 0, d / 2 + 0.015);
  }
  extrude(o, m, shape, d);
  return o;
}
export function wire(p, m, points, r = 0.025) {
  const path = new THREE.CatmullRomCurve3(points.map((a) => new THREE.Vector3(...a)));
  return mesh(p, new THREE.TubeGeometry(path, Math.max(points.length * 2, 24), r, 8), m);
}
export function coil(p, r, length, count, ...xyz) {
  const points = Array.from({ length: count * 16 + 1 }, (_, i) => [
    r * Math.cos((i * turn) / 16),
    r * Math.sin((i * turn) / 16),
    length * (i / (count * 16) - 0.5),
  ]);
  const o = group(p, ...xyz);
  wire(o, metal(INK.copper), points, (length / count) * 0.46);
  return o;
}
export function rod(p, m, r) {
  const o = disk(p, m, r, 1);
  return (a, b) => {
    const u = new THREE.Vector3(...a),
      v = new THREE.Vector3(...b);
    o.position.lerpVectors(u, v, 0.5);
    o.scale.y = u.distanceTo(v);
    o.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), v.sub(u).normalize());
  };
}
export function bolt(p, x, y, z, r = 0.08) {
  disk(p, metal(), r, 0.05, x, y, z);
  mesh(p, new THREE.CylinderGeometry(r * 0.52, r * 0.52, 0.02, 6), metal(INK.dark), x, y, z + 0.022).rotation.x = Math.PI / 2;
}
export function board(p, w, h, color = INK.board) {
  box(p, plastic(color), w, h, 0.11, 0, 0, 0, 0.05);
  for (const x of [-1, 1]) for (const y of [-1, 1]) ring(p, metal(INK.gold), 0.092, 0.055, 0.02, x * (w / 2 - 0.18), y * (h / 2 - 0.18), 0.065);
}
export function chip(p, w, h, pins, ...xyz) {
  const o = group(p, ...xyz);
  box(o, plastic(), w, h, 0.19);
  disk(o, plastic(INK.steel), 0.036, 0.01, -w * 0.34, h * 0.32, 0.1);
  for (let i = 0; i < pins; i++)
    for (const side of [-1, 1]) box(o, metal(), 0.19, h / (pins * 2), 0.06, side * (w / 2 + 0.055), h * ((i + 0.5) / pins - 0.5), -0.06, 0.008);
  return o;
}
export function bearing(p, r, ...xyz) {
  const o = group(p, ...xyz);
  ring(o, metal(), r, r * 0.78, 0.18);
  ring(o, metal(), r * 0.51, r * 0.3, 0.18);
  for (let i = 0; i < 10; i++)
    mesh(
      o,
      new THREE.SphereGeometry(r * 0.13, 12, 10),
      metal(INK.gold),
      r * 0.645 * Math.cos((i * turn) / 10),
      r * 0.645 * Math.sin((i * turn) / 10),
      0
    );
  return o;
}
export function link(p, length, color = INK.blue) {
  box(p, metal(color), length, 0.31, 0.19, length / 2);
  box(p, metal(INK.dark), length * 0.58, 0.12, 0.02, length / 2, 0, 0.1);
  for (const x of [0, length]) disk(p, metal(color), 0.22, 0.21, x);
}
