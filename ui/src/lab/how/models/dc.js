import { group, disk, box, metal, plastic, ring, INK, coil, bearing, wire } from './kit';
import { turn } from '../physics';

export default function dc(root, part) {
  const rotor = part(root, 'Armature', 'These copper loops turn with the shaft. Current makes each iron core a temporary magnet.');
  disk(rotor, metal(), 0.115, 3.75, 0, 0, 0.25);
  disk(rotor, metal(INK.dark), 0.36, 1.52);
  for (let i = 0; i < 3; i++) {
    const pole = group(rotor);
    pole.rotation.z = (i * turn) / 3;
    box(pole, metal(), 0.44, 0.52, 1.55, 0, 0.51);
    const winding = coil(pole, 0.32, 0.45, 10, 0, 0.52);
    winding.rotation.x = Math.PI / 2;
    winding.scale.y = 2.7;
    ring(pole, metal(), 0.91, 0.79, 1.62, 0, 0, 0, 0.94, 2.2);
  }
  const comm = part(
    rotor,
    'Commutator',
    'The brushes touch different copper strips as the shaft turns. Orange shows where current enters. Blue shows where it leaves.',
    0,
    0,
    -1.06
  );
  const contacts = Array.from({ length: 3 }, (_, i) =>
    ring(comm, metal(INK.copper), 0.32, 0.135, 0.41, 0, 0, 0, (i * turn) / 3, (i * turn) / 3 + 1.99)
  );
  const shell = part(root, 'Magnets', 'The red and blue arcs give the coils a fixed field to push against.');
  shell.userData.anchor = group(shell, -1.05, 0.28, 0.13);
  ring(shell, metal(), 1.22, 1.14, 2.56, 0, 0, -0.18, 2.45, 7.15);
  for (const side of [-1, 1]) {
    const pole = group(shell);
    pole.rotation.z = (side * Math.PI) / 2;
    ring(pole, plastic(side > 0 ? INK.red : INK.blue), 1.13, 0.97, 1.84, 0, 0, 0, 0.52, 2.62);
  }
  const brushes = part(root, 'Brushes', 'Spring pressure keeps these carbon blocks touching the moving copper strips.');
  brushes.userData.anchor = group(brushes, 0, 0.78, -1.27);
  disk(brushes, plastic(), 1.16, 0.18, 0, 0, -1.55);
  for (const side of [-1, 1]) {
    box(brushes, plastic(), 0.26, 0.4, 0.24, 0, side * 0.51, -1.06);
    box(brushes, metal(INK.gold), 0.32, 0.09, 1, 0, side * 0.74, -1.38);
    wire(
      brushes,
      plastic(side > 0 ? INK.red : INK.dark),
      [
        [0, side * 0.74, -1.8],
        [0, side * 0.75, -2.05],
        [0, side * 0.44, -2.4],
      ],
      0.052
    );
  }
  const nose = part(root, 'Bearing', 'Balls roll between two rings so the shaft can spin without rubbing on the cover.');
  ring(nose, metal(), 1.2, 0.43, 0.12);
  bearing(nose, 0.43);
  return (m, t, o) => {
    rotor.rotation.z = (m.omega * t) / 100;
    const segment = (a) => Math.floor((((((a - rotor.rotation.z) % turn) + turn) % turn) * 3) / turn);
    contacts.forEach((strip, i) =>
      strip.material.color.set(i === segment(turn / 4) ? INK.accent : i === segment(-turn / 4) ? INK.blue : INK.copper)
    );
    nose.position.z = 1.2 + o * 1.45;
    shell.position.z = -o * 1.75;
    brushes.position.z = -o * 1.7;
  };
}
