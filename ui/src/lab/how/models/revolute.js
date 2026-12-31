import { link, metal, plastic, disk, box, bearing, ring, group, INK, bolt } from './kit';
import { rad } from '../physics';

export default function revolute(root, part) {
  const frame = part(root, 'Stops', 'Two blocks mark the ends of safe travel. A drive that keeps pushing here can overheat.', -0.85);
  ring(frame, metal(INK.dark), 0.86, 0.4, 0.25);
  for (const s of [-1, 1]) {
    const stop = group(frame);
    stop.rotation.z = s * 83 * rad;
    box(stop, plastic(INK.accent), 0.39, 0.16, 0.39, 0.72, 0, 0.22);
  }
  const hinge = part(root, 'Pivot', 'The shaft carries the load. A bearing lets it rotate about one fixed axis.', -0.85);
  bearing(hinge, 0.4);
  disk(hinge, metal(), 0.12, 0.91);
  const arm = part(root, 'Lever', 'A longer lever puts the weight farther from the pivot. The turning effect is greatest when level.', -0.85);
  const bar = group(arm);
  link(bar, 1.8);
  const load = part(arm, 'Weight', 'Gravity pulls straight down. Only the horizontal distance to the pivot sets its turning effect.');
  disk(load, metal(INK.gold), 0.27, 0.45);
  bolt(load, 0, 0, 0.25);
  return (m, t, o) => {
    frame.position.z = -o * 0.68;
    arm.position.z = 0.28 + o * 0.46;
    arm.rotation.z = m.angle;
    bar.scale.x = m.cm / 18;
    load.position.set(m.cm / 10, 0, 0.21 + o * 0.44);
    load.scale.setScalar(0.7 + 0.36 * m.mass);
  };
}
