import { group, disk, box, metal, plastic, ring, INK, coil, gear, bolt, bearing } from './kit';
import { turn } from '../physics';

export default function stepper(root, part) {
  const shaft = part(root, 'Toothed rotor', 'Two stacks of 50 teeth sit half a tooth apart. A magnetic pull lines up one stack at a time.');
  disk(shaft, metal(), 0.17, 3.5, 0, 0, 0.45);
  for (const s of [-1, 1]) gear(shaft, metal(s < 0 ? INK.dark : INK.steel), 50, 0.68, 0.52, 0, 0, s * 0.31).rotation.z = (s * turn) / 200;
  box(shaft, plastic(INK.accent), 0.03, 0.12, 0.55, 0, 0.15, 1.92);
  const field = part(root, 'Phase coils', 'The driver changes which winding pulls next. A full sequence moves four steps.');
  ring(field, metal(INK.dark), 1.58, 1.38, 1.6);
  box(field, metal(INK.dark), 3.16, 3.16, 0.33, 0, 0, -0.96, 0.12);
  for (const x of [-1.33, 1.33]) for (const y of [-1.33, 1.33]) disk(field, metal(), 0.073, 1.62, x, y);
  const lights = [];
  for (let i = 0; i < 8; i++) {
    const pole = group(field);
    pole.rotation.z = (i * turn) / 8;
    box(pole, metal(), 0.33, 0.65, 1.2, 0, 1.08);
    const winding = coil(pole, 0.27, 0.51, 10, 0, 1.09);
    winding.scale.y = 2.3;
    winding.rotation.x = Math.PI / 2;
    lights.push(box(pole, plastic(), 0.19, 0.16, 0.06, 0, 1.06, 0.69));
  }
  const face = part(root, 'End plate', 'The square mounting face keeps the bearing centered. Loose mounting screws let the whole motor shake.');
  box(face, metal(), 3.16, 3.16, 0.22, 0, 0, 0, 0.11);
  ring(face, metal(INK.dark), 0.84, 0.46, 0.1, 0, 0, 0.15);
  bearing(face, 0.45, 0, 0, 0.17);
  for (const x of [-1.29, 1.29]) for (const y of [-1.29, 1.29]) bolt(face, x, y, 0.12, 0.12);
  return (m, t, o) => {
    face.position.z = 0.97 + 1.5 * o;
    field.position.z = -1.25 * o;
    const steps = Math.floor((m.rate * t) / 10);
    shaft.rotation.z = m.lost ? 0 : (steps * turn) / 200;
    lights.forEach((lamp, i) => lamp.material.color.set((i + 4 - (steps % 4)) % 4 < 2 ? INK.accent : INK.blue));
  };
}
