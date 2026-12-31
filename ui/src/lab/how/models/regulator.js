import { board, chip, disk, box, metal, plastic, INK, ring, coil, bolt } from './kit';

export default function regulator(root, part) {
  const linear = part(root, 'Linear regulator', 'A transistor drops the extra voltage. Its metal tab carries heat into the fins.', -1.04);
  board(linear, 1.88, 2.46);
  box(linear, metal(), 0.74, 1.18, 0.12, 0, 0.18, 0.15);
  bolt(linear, 0, 0.61, 0.23);
  box(linear, plastic(), 0.84, 0.64, 0.21, 0, -0.09, 0.24);
  for (let i = -1; i <= 1; i++) box(linear, metal(), 0.078, 0.55, 0.07, i * 0.25, -0.67, 0.15);
  const sink = part(linear, 'Heat sink', 'Fins give the air more hot surface to carry heat away from.');
  box(sink, metal(INK.dark), 1.52, 1.88, 0.1);
  for (let i = -4; i <= 4; i++) box(sink, metal(), 0.068, 1.88, 0.52, i * 0.16, 0, -0.3);
  const buck = part(root, 'Buck switch', 'The switch feeds short bursts of energy into a coil. Green marks the on interval.', 1.04);
  board(buck, 1.88, 2.46, INK.blue);
  chip(buck, 0.51, 0.71, 4, -0.42, -0.46, 0.17);
  const led = disk(buck, plastic(), 0.092, 0.05, -0.42, -0.45, 0.29);
  const choke = part(buck, 'Inductor', 'Current builds a magnetic field in the coil. The field keeps current flowing between pulses.', 0, 0.51);
  disk(choke, metal(INK.dark), 0.41, 0.52);
  coil(choke, 0.42, 0.44, 8);
  const cap = part(buck, 'Capacitor', 'Stored charge smooths out the small changes in output voltage.', 0.48, -0.52);
  disk(cap, plastic(), 0.24, 0.62);
  disk(cap, metal(), 0.22, 0.04, 0, 0, 0.32);
  ring(cap, metal(), 0.25, 0.2, 0.04, 0, 0, -0.24);
  return (m, t, o) => {
    cap.position.z = 0.38 + o * 0.55;
    choke.position.z = 0.34 + o * 0.96;
    sink.position.z = -0.13 - o * 0.91;
    led.material.color.set(m.i && t % 1 < m.duty ? INK.green : INK.dark);
  };
}
