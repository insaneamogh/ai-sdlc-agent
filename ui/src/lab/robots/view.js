import * as THREE from 'three';
import { INK } from '../Stage';

const CREASE = Math.cos((32 * Math.PI) / 180);
/** Smooth shading on round parts, sharp edges elsewhere: corners share a normal only with faces that point nearly the same way. */
function shaded({ points, index }) {
  const corners = new Float32Array(index.length * 3);
  const normals = new Float32Array(index.length * 3);
  const faces = [];
  const at = new Map();
  const [a, b, c, u, v] = Array.from({ length: 5 }, () => new THREE.Vector3());
  for (let f = 0; f < index.length; f += 3) {
    a.fromArray(points, index[f] * 3); b.fromArray(points, index[f + 1] * 3); c.fromArray(points, index[f + 2] * 3);
    const normal = new THREE.Vector3().crossVectors(u.subVectors(b, a), v.subVectors(c, a)); // longer for larger faces
    faces.push([normal, normal.clone().normalize()]);
    for (let k = 0; k < 3; k += 1) { const p = index[f + k] * 3; const key = `${points[p].toFixed(5)},${points[p + 1].toFixed(5)},${points[p + 2].toFixed(5)}`; if (!at.has(key)) at.set(key, []); at.get(key).push(f / 3); corners.set([points[p], points[p + 1], points[p + 2]], (f + k) * 3); }
  }
  for (let f = 0; f < index.length; f += 3) for (let k = 0; k < 3; k += 1) {
    const p = index[f + k] * 3;
    const own = faces[f / 3][1];
    u.set(0, 0, 0);
    at.get(`${points[p].toFixed(5)},${points[p + 1].toFixed(5)},${points[p + 2].toFixed(5)}`).forEach((o) => { if (faces[o][1].dot(own) > CREASE) u.add(faces[o][0]); });
    u.normalize().toArray(normals, (f + k) * 3);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(corners, 3));
  g.setAttribute('normal', new THREE.BufferAttribute(normals, 3));
  return g;
}

function shape(s) {
  const [a, b, c] = s.size;
  if (s.type === 'box') return new THREE.BoxGeometry(2 * a, 2 * b, 2 * c);
  if (s.type === 'sphere') return new THREE.SphereGeometry(a, 28, 18);
  if (s.type === 'ellipsoid') return new THREE.SphereGeometry(1, 28, 18).scale(a, b, c);
  if (s.type === 'cylinder') return new THREE.CylinderGeometry(a, a, 2 * b, 40).rotateX(Math.PI / 2);
  if (s.type === 'capsule') return new THREE.CapsuleGeometry(a, 2 * b, 8, 20).rotateX(Math.PI / 2);
  return s.mesh ? shaded(s.mesh) : null;
}

/**
 * Draws a World on a Stage. Physics has z up, the stage has y up, so everything hangs in a turned group.
 * show: { forces, inside, trail, senses } switches what engineers want to see.
 */
export function draw(stage, runner, { follow, about = {} } = {}) {
  const { world } = runner;
  const root = new THREE.Group();
  root.rotation.x = -Math.PI / 2;
  stage.scene.add(root);
  const cache = new Map();
  const parts = [];
  const bodies = new Map();
  world.shapes().forEach((s) => {
    if (s.type === 'plane' || s.type === 'heightfield') return;
    const key = s.mesh ? `mesh${s.mesh.id}` : null;
    const geometry = (key && cache.get(key)) || shape(s);
    if (!geometry) return;
    if (key) cache.set(key, geometry);
    const [r, g, b, alpha] = s.colour;
    const hull = s.group === 3; // simple shapes that only the physics uses
    const lift = Math.max(0, 0.24 - Math.max(r, g, b)); // black parts would vanish on the dark page
    const colour = new THREE.Color(r + lift, g + lift, b + lift);
    const grey = Math.max(r, g, b) - Math.min(r, g, b) < 0.06;
    const material = hull ? new THREE.MeshBasicMaterial({ color: INK.blue, wireframe: true, transparent: true, opacity: 0.35 })
      : new THREE.MeshStandardMaterial({ color: colour.convertSRGBToLinear(), roughness: grey && r > 0.6 && !s.mesh ? 0.35 : 0.58, metalness: grey && r > 0.6 && !s.mesh ? 0.7 : 0.06, transparent: alpha < 1, opacity: alpha });
    const mesh = new THREE.Mesh(geometry, material);
    mesh.matrixAutoUpdate = false;
    mesh.visible = !hull;
    root.add(mesh);
    parts.push({ mesh, id: s.id, hull, solid: material.opacity, bodyName: s.bodyName });
    if (!hull && about[s.bodyName]) { stage.pick(mesh, s.bodyName); bodies.set(s.bodyName, mesh); }
  });

  const arrows = Array.from({ length: 16 }, () => { const arrow = new THREE.ArrowHelper(new THREE.Vector3(0, 0, 1), new THREE.Vector3(), 0.1, INK.yellow); arrow.visible = false; root.add(arrow); return arrow; });
  const path = new THREE.BufferGeometry();
  const spots = new Float32Array(1500 * 3);
  path.setAttribute('position', new THREE.BufferAttribute(spots, 3));
  path.setDrawRange(0, 0);
  const trail = new THREE.Line(path, new THREE.LineBasicMaterial({ color: INK.accent }));
  trail.frustumCulled = false;
  root.add(trail);
  let count = 0;
  const beam = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3()]), new THREE.LineBasicMaterial({ color: '#7dd3fc', transparent: true, opacity: 0.8 }));
  beam.frustumCulled = false;
  root.add(beam);
  const mark = new THREE.Mesh(new THREE.SphereGeometry(1, 16, 12), new THREE.MeshBasicMaterial({ color: INK.accent, transparent: true, opacity: 0.7 }));
  root.add(mark);

  // The floor sensors of a robot that runs a program from outside, lit when they see something dark.
  const eyes = (runner.wires?.eyes || []).filter(() => runner.id === 'rover').map((eye) => { const dot = new THREE.Mesh(new THREE.SphereGeometry(0.0065, 12, 8), new THREE.MeshBasicMaterial({ color: INK.blue })); root.add(dot); return { eye, dot }; });

  const last = new THREE.Vector3();
  const now = new THREE.Vector3();
  const chase = follow && world.id('body', follow) >= 0;
  const spot = (out) => { const p = world.body(follow); return out.set(p[0], p[2], -p[1]); };
  if (chase) spot(last);
  let round = 0;

  return {
    bodies,
    update(show) {
      const { geom_xpos: p, geom_xmat: m } = world.data;
      parts.forEach(({ mesh, id, hull, solid }) => {
        const [i, j] = [id * 3, id * 9];
        mesh.matrix.set(m[j], m[j + 1], m[j + 2], p[i], m[j + 3], m[j + 4], m[j + 5], p[i + 1], m[j + 6], m[j + 7], m[j + 8], p[i + 2], 0, 0, 0, 1);
        mesh.matrixWorldNeedsUpdate = true;
        if (hull) mesh.visible = !!show.inside;
        else if (mesh.userData.seen !== !!show.inside) { mesh.userData.seen = !!show.inside; mesh.material.transparent = show.inside || solid < 1; mesh.material.opacity = show.inside ? 0.28 : solid; mesh.material.needsUpdate = true; }
      });
      const touch = show.forces ? world.contacts().filter((c) => c.force > 0.02).slice(0, arrows.length) : [];
      const most = Math.max(0.5, ...touch.map((c) => c.force));
      const size = stage.camera.position.distanceTo(stage.controls.target);
      arrows.forEach((a, i) => { const c = touch[i]; a.visible = !!c; if (c) { a.position.set(...c.at); a.setDirection(now.set(...c.normal).normalize()); a.setLength(size * (0.02 + (0.1 * c.force) / most), size * 0.015, size * 0.009); } });
      const tip = runner.id === 'arm' ? world.site('grip') : chase ? world.body(follow) : null;
      round += 1;
      if (tip && round % 4 === 0 && !runner.held) { const k = Math.max(0, count - 1) * 3; if (!count || Math.hypot(spots[k] - tip[0], spots[k + 1] - tip[1], spots[k + 2] - tip[2]) > size * 0.004) { if (count >= 1500) { spots.copyWithin(0, 300); count -= 100; } spots.set(tip, count * 3); count += 1; path.setDrawRange(0, count); path.attributes.position.needsUpdate = true; } }
      trail.visible = !!show.trail;
      beam.visible = false;
      mark.visible = false;
      if (show.senses && runner.id === 'rover') {
        const from = world.site('front');
        const m = world.turned('robot');
        const turn = ((runner.machine.head || 0) * Math.PI) / 180;
        const to = [0, 3, 6].flatMap((r) => [m[r] * Math.cos(turn) + m[r + 1] * Math.sin(turn), 0, 0]);
        const d = Math.min(4, world.ray(from, [to[0], to[3], to[6]], world.id('body', 'robot')));
        const end = [from[0] + to[0] * d, from[1] + to[3] * d, from[2] + to[6] * d];
        beam.geometry.attributes.position.array.set([...from, ...end]);
        beam.geometry.attributes.position.needsUpdate = true;
        beam.visible = !runner.wires || runner.wires.sonars.length > 0;
        if (beam.visible && d < 4) { mark.visible = true; mark.position.set(...end); mark.scale.setScalar(size * 0.007); }
      }
      eyes.forEach(({ eye, dot }) => { const [x, y] = runner.machine.under(0.1, runner.wires.wiring.mirror ? -eye.left : eye.left); dot.position.set(x, y, 0.009); dot.material.color.set(eye.seen > 0.5 ? INK.accent : '#7dd3fc'); });
      if (show.senses && runner.id === 'drone' && runner.machine.on) { mark.visible = true; mark.position.set(...runner.machine.aim); mark.scale.setScalar(size * 0.01); }
      if (chase) { spot(now); if (show.follow) { stage.camera.position.add(now).sub(last); stage.controls.target.add(now).sub(last); } last.copy(now); }
    },
    clearTrail() { count = 0; path.setDrawRange(0, 0); },
  };
}
