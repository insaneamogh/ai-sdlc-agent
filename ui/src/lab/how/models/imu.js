import { board, box, metal, plastic, glass, INK, chip, wire, disk } from './kit';
export default function imu(root, part) {
  const pcb = part(root, 'Circuit board', 'The board tilts with the robot. The orange arm shows the angle estimated from both sensors.');
  board(pcb, 3.32, 2.32, INK.blue);
  for (let i = 0; i < 8; i++) box(pcb, metal(INK.gold), 0.08, 0.08, 0.78, -1.12 + i * 0.32, -0.91, 0.09);
  chip(pcb, 0.29, 0.52, 3, -1.12, 0, 0.16);
  for (let i = 0; i < 4; i++) box(pcb, metal(INK.steel), 0.32, 0.13, 0.09, 1.14, i * 0.34 - 0.46, 0.11);
  const cap = part(pcb, 'Package', 'This sealed lid protects moving structures much thinner than a hair.');
  box(cap, glass(INK.dark, 0.63), 1.48, 1.32, 0.28);
  const accel = part(
    pcb,
    'Accelerometer',
    'A tiny mass hangs on springs. Gravity shifts it as the board tilts. Shaking it also shifts the mass.',
    -0.36,
    0
  );
  const proof = box(accel, metal(), 0.32, 0.55, 0.09);
  for (const s of [-1, 1])
    wire(
      accel,
      metal(INK.gold),
      Array.from({ length: 9 }, (_, i) => [i % 2 ? 0.12 : -0.12, s * (0.26 + 0.035 * i), 0]),
      0.018
    );
  const gyro = part(
    pcb,
    'Gyroscope',
    'A vibrating structure senses rotation. Adding up tiny rate errors slowly changes the reported angle.',
    0.36
  );
  for (const x of [-0.13, 0.13]) {
    box(gyro, metal(INK.gold), 0.15, 0.81, 0.08, x);
    for (let i = 0; i < 7; i++) box(gyro, metal(), 0.28, 0.036, 0.06, x, 0.1 * i - 0.3, 0.06);
  }
  const needle = part(
    root,
    'Estimate',
    'Watch the pointer against the board edge. The filter reduces the slow drift of the gyro and the fast shake of the tilt reading.'
  );
  box(needle, plastic(INK.accent), 1.67, 0.048, 0.05, 0.8);
  disk(needle, metal(), 0.083, 0.08);
  return (m, t, o) => {
    const sample = m.trace[Math.floor((t % 10) * 100)];
    pcb.rotation.z = sample.truth;
    needle.rotation.z = sample.estimate;
    needle.position.z = 0.57 + o * 1.21;
    cap.position.z = 0.35 + o * 1.17;
    accel.position.z = gyro.position.z = 0.18 + o * 0.36;
    proof.position.x = 0.14 * Math.sin(sample.accel);
  };
}
