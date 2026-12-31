import { group, disk, metal, plastic, INK, bearing, link, ring, box, bolt } from './kit';
import { rad } from '../physics';

export function jointModel(root, part) {
  const drive = part(root, 'Drive', 'The motor can push either way up to 1.4 N·m. The bar shows the direction and size of its command.');
  disk(drive, metal(INK.dark), 0.52, 0.78, 0, 0, -0.41);
  bearing(drive, 0.39);
  const bar = box(drive, plastic(INK.accent), 1, 0.075, 0.08, 0, 0.65, 0.05);
  const arm = part(root, 'Moving arm', 'The arm starts hanging down. As it rises, gravity pulls harder around the pivot.');
  link(arm, 1.68);
  bolt(arm, 0, 0, 0.13);
  const weight = part(arm, 'Load', 'More mass needs more holding torque. It also takes more torque to speed up or slow down.', 1.68);
  disk(weight, metal(INK.gold), 0.29, 0.43);
  const goal = part(root, 'Goal', 'The green ring marks 60° from straight down. The controller tries to bring the weight here.');
  goal.userData.anchor = group(goal, 1.68 * Math.cos(-30 * rad), -0.84, -0.16);
  arm.userData.anchor = group(arm, 0.84);
  ring(goal, plastic(INK.green), 0.39, 0.345, 0.065, 1.68 * Math.cos(-30 * rad), -0.84, -0.16);
  return (m, t, o) => {
    const sample = m.trace[Math.floor((t % 6) * 100)];
    arm.rotation.z = sample.angle - Math.PI / 2;
    arm.position.z = 0.2 + o * 0.48;
    weight.position.z = 0.19 + o * 0.55;
    weight.scale.setScalar(0.71 + m.mass * 0.33);
    drive.position.z = -o * 0.45;
    bar.scale.x = Math.max(0.001, Math.abs(sample.drive) / 1.4);
    bar.position.x = sample.drive / 2.8;
    return sample;
  };
}

export default function pid(root, part) {
  const pivot = group(root, -0.52, 0.33);
  return jointModel(pivot, part);
}
