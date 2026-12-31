import { group, disk, box, metal, plastic, ring, INK, coil, bolt } from './kit';
import { turn, commutate } from '../physics';

export default function bldc(root, part) {
  const stator = part(root, 'Stator', 'Six iron teeth carry three pairs of coils. Each pair is one phase, a circuit the driver can switch.');
  disk(stator, metal(INK.dark), 0.56, 0.75);
  const poles = Array.from({ length: 6 }, (_, i) => {
    const pole = group(stator);
    pole.rotation.z = (i * turn) / 6;
    box(pole, metal(), 0.36, 0.8, 0.52, 0, 0.79);
    const winding = coil(pole, 0.31, 0.6, 12, 0, 0.81);
    winding.rotation.x = Math.PI / 2;
    ring(pole, metal(), 1.27, 1.15, 0.68, 0, 0, 0, 1.17, 1.97);
    return disk(pole, plastic(), 0.105, 0.06, 0, 0.76, 0.36);
  });
  const rotor = part(root, 'Rotor bell', 'The outer cup carries four magnets. Their alternating poles follow the field of the coils.');
  ring(rotor, metal(INK.blue), 1.52, 1.44, 1.1);
  ring(rotor, metal(INK.dark), 1.53, 1.37, 0.09, 0, 0, 0.56);
  for (let i = 0; i < 4; i++) {
    const spoke = group(rotor);
    spoke.rotation.z = (i * turn) / 4;
    ring(spoke, plastic(i % 2 ? INK.blue : INK.red), 1.43, 1.32, 0.94, 0, 0, 0, 0.04, 1.53);
    box(spoke, metal(INK.blue), 1.35, 0.22, 0.12, 0.71, 0, 0.58);
    bolt(spoke, 1.23, 0, 0.65);
  }
  disk(rotor, metal(), 0.15, 2.3, 0, 0, 0.34);
  const drive = part(
    root,
    'Driver',
    'Electronic switches send current into one phase and back through another. Orange marks entry, blue marks return.'
  );
  disk(drive, plastic(INK.board), 1.25, 0.12);
  for (let i = 0; i < 6; i++) box(drive, plastic(), 0.36, 0.3, 0.12, 0.89 * Math.cos((i * turn) / 6), 0.89 * Math.sin((i * turn) / 6), 0.12);
  return (m, t, o) => {
    rotor.position.z = o * 1.65;
    drive.position.z = -0.7 - o * 0.85;
    rotor.rotation.z = (m.omega * t) / 100;
    const state = commutate(rotor.rotation.z);
    poles.forEach((lamp, i) => lamp.material.color.set([INK.blue, INK.dark, INK.accent][state[i % 3] + 1]));
    stator.userData.status = state.map((v, i) => 'ABC'[i] + ['−', ' off', '+'][v + 1]).join('  ');
  };
}
