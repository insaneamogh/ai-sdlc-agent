import { group, disk, box, metal, INK, wire, bolt } from './kit';
import { turn, screwPosition } from '../physics';

export default function linear(root, part) {
  const shaft = part(root, 'Lead screw', 'The raised spiral is a thread. One turn moves the nut by the lead, the distance between turns here.');
  const screw = group(shaft);
  screw.rotation.y = Math.PI / 2;
  disk(screw, metal(), 0.118, 4.24);
  shaft.userData.anchor = group(shaft, -1.34);
  const threads = new Map();
  const nut = part(root, 'Nut', 'The nut fits around the thread. The guide stops it spinning, so it has to travel along the screw.');
  disk(nut, metal(INK.gold), 0.3, 0.59).rotation.z = Math.PI / 2;
  box(nut, metal(INK.blue), 0.72, 0.2, 1.42, 0, -0.36);
  const guide = part(root, 'Guide rods', 'These smooth rods take side loads so the screw can push straight.');
  for (const z of [-0.57, 0.57]) {
    disk(guide, metal(), 0.08, 4, 0, -0.36, z).rotation.z = Math.PI / 2;
    disk(nut, metal(INK.dark), 0.16, 0.75, 0, -0.36, z).rotation.z = Math.PI / 2;
  }
  for (const x of [-1.87, 1.87]) {
    box(guide, metal(INK.dark), 0.22, 0.98, 1.65, x, -0.16);
    bolt(guide, x, -0.23, 0.83);
  }
  return (m, t, o) => {
    if (!threads.has(m.mm)) {
      const turns = 36 / m.mm;
      const points = Array.from({ length: Math.ceil(turns * 20) + 1 }, (_, i) => {
        const u = i / Math.ceil(turns * 20);
        return [0.15 * Math.cos(turn * turns * u), 0.15 * Math.sin(turn * turns * u), 3.6 * (u - 0.5)];
      });
      threads.set(m.mm, wire(screw, metal(), points, 0.043));
    }
    threads.forEach((object, k) => {
      object.visible = k === m.mm;
    });
    const { distance, angle } = screwPosition(m.speed, m.mm / 1000, t);
    screw.rotation.z = angle;
    nut.position.set(100 * distance - 1, o * 0.82, 0);
    guide.position.y = -0.67 * o;
  };
}
