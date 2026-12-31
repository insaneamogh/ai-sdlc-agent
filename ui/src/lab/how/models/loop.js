import { group, board, chip, box, disk, metal, plastic, INK } from './kit';
import { jointModel } from './pid';

export default function loop(root, part) {
  const joint = jointModel(group(root, 0.27, 0.47), part);
  const pcb = part(
    root,
    'Microcontroller',
    'Each update reads the angle and calculates a new command. The motor keeps the last command between updates.',
    -1.35,
    0
  );
  board(pcb, 1.64, 2.54, INK.blue);
  chip(pcb, 0.73, 0.96, 9, 0, 0.19, 0.16);
  for (const x of [-0.68, 0.68]) for (let i = -4; i <= 4; i++) box(pcb, metal(INK.gold), 0.065, 0.065, 0.46, x, i * 0.2, 0.13);
  const clock = part(pcb, 'Timer', 'The timer sets the update period. The orange bar shows the length of the last interval.', 0, -0.71);
  box(clock, metal(), 0.64, 0.29, 0.16);
  disk(clock, plastic(), 0.042, 0.02, -0.21, 0, 0.09);
  const gauge = box(clock, plastic(INK.accent), 1, 0.066, 0.04, 0, -0.26, 0.06);
  return (m, t, o) => {
    const sample = joint(m, t, o);
    pcb.position.z = -0.32 - o * 0.47;
    clock.position.z = 0.16 + o * 1.1;
    gauge.scale.x = sample.lastDt / 0.285;
    clock.userData.status = Math.round(sample.lastDt * 1000) + ' ms';
  };
}
