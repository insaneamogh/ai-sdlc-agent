import { THREE, add, disk, ring, box, metal, plastic, glass, INK, rod, bolt } from './kit';
import { turn, room } from '../physics';

export default function lidar(root, part) {
  room.forEach(([x, y], i) => {
    const [a, b] = room[(i + 1) % room.length];
    const wall = box(root, metal(), Math.hypot(a - x, b - y) + 0.03, 0.055, 0.42, (x + a) / 2, (y + b) / 2, -0.11);
    wall.rotation.z = Math.atan2(b - y, a - x);
  });
  const base = part(root, 'Drive base', 'A motor turns the head. Its angle tells the scanner which way each measurement points.');
  disk(base, plastic(), 0.26, 0.16);
  for (let i = 0; i < 4; i++) bolt(base, 0.19 * Math.sin((turn * i) / 4), 0.19 * Math.cos((turn * i) / 4), 0.093, 0.03);
  const head = part(base, 'Laser head', 'A light source and receiver turn together. Orange shows the path to the first wall.');
  disk(head, metal(INK.dark), 0.2, 0.17);
  ring(head, plastic(INK.accent), 0.2, 0.16, 0.02, 0, 0, 0.09);
  box(head, glass(INK.blue, 0.8), 0.08, 0.15, 0.11, 0.19, 0, 0);
  const beam = rod(root, plastic(INK.accent), 0.012);
  const cloud = part(root, 'Point cloud', 'Each green dot is a wall hit. The recess casts a shadow where the laser cannot see.');
  const geometry = new THREE.BufferGeometry();
  const coords = new THREE.BufferAttribute(new Float32Array(360 * 3), 3);
  geometry.setAttribute('position', coords);
  const points = add(cloud, new THREE.Points(geometry, new THREE.PointsMaterial({ color: INK.green, size: 0.055 })));
  points.frustumCulled = false;
  let previous;
  return (m, t, o) => {
    if (previous !== m) {
      m.hits.forEach((h, i) => coords.setXYZ(i, h.x, h.y, 0.16));
      coords.needsUpdate = true;
      previous = m;
    }
    const n = m.hits.length,
      i = Math.floor(((t % 4) * n) / 4),
      h = m.hits[i];
    base.position.set(m.x, m.y, -0.03);
    head.position.z = 0.19 + o * 0.75;
    head.rotation.z = (i * turn) / n;
    beam([m.x, m.y, 0.16 + o * 0.75], [h.x, h.y, 0.16 + o * 0.75]);
    cloud.position.z = 0.75 * o;
    geometry.setDrawRange(0, i + 1);
    head.userData.status = h.distance.toFixed(2) + ' m';
  };
}
