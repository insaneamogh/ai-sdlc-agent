import { group, disk, box, metal, plastic, glass, INK, gear, chip, bolt, wire } from './kit';

export default function servo(root, part) {
  const motor = part(root, 'Motor', 'A small motor turns quickly. Reversing its current turns the horn back.');
  disk(motor, metal(), 0.54, 1.65, -0.91, 0, -0.44);
  disk(motor, plastic(), 0.55, 0.16, -0.91, 0, -1.31);
  motor.userData.anchor = group(motor, -0.91, 0, -0.62);
  const pinion = gear(motor, metal(INK.gold), 12, 0.26, 0.18, -0.91, 0, 0.59);
  const train = part(root, 'Reduction gears', 'Two small gears drive larger ones. The output turns more slowly and can push harder.');
  train.userData.anchor = group(train, 0, 0, 0.85);
  const first = gear(train, plastic(INK.white), 30, 0.65, 0.18, 0, 0, 0.59);
  const second = gear(train, metal(INK.gold), 12, 0.26, 0.18, 0, 0, 0.85);
  const last = gear(train, plastic(INK.white), 30, 0.65, 0.18, 0.91, 0, 0.85);
  const pot = part(root, 'Potentiometer', 'A contact turns with the output. Its voltage tells the circuit where the horn is.', 0.91, 0);
  disk(pot, metal(INK.gold), 0.49, 0.58, 0, 0, 0.02);
  disk(pot, plastic(), 0.36, 0.09, 0, 0, 0.35);
  disk(pot, metal(), 0.12, 1.04, 0, 0, 0.81);
  const pcb = part(
    root,
    'Control board',
    'This circuit compares the requested angle with the measured angle and drives the motor to close the gap.'
  );
  box(pcb, plastic(INK.board), 1.44, 1.26, 0.11, 0.75, 0, -1.14);
  pcb.userData.anchor = group(pcb, 0.75, 0, -1.14);
  chip(pcb, 0.62, 0.8, 6, 0.75, 0, -1);
  [INK.accent, INK.red, INK.dark].forEach((c, i) =>
    wire(
      pcb,
      plastic(c),
      [
        [1, 0.1 * i, -1.1],
        [1.7, 0.1 * i, -1.16],
        [2.12, 0.1 * i - 0.39, -1.36],
      ],
      0.046
    )
  );
  const horn = part(root, 'Horn', 'This lever bolts to the output shaft. Choose a hole near the center for more push.', 0.91, 0);
  disk(horn, plastic(INK.white), 0.27, 0.31);
  box(horn, plastic(INK.white), 2.28, 0.29, 0.14, 0, 0, 0.12);
  for (const s of [-1, 1]) for (let i = 1; i <= 4; i++) disk(horn, plastic(), 0.05, 0.012, s * (0.16 + i * 0.2), 0, 0.196);
  bolt(horn, 0, 0, 0.21);
  const cover = part(root, 'Case', 'The case holds the shafts at the spacing their teeth need.');
  box(cover, glass(INK.blue, 0.17), 3.36, 1.58, 2.58, 0, 0, -0.16, 0.09);
  for (const x of [-1.85, 1.85]) box(cover, plastic(INK.blue), 0.39, 1.52, 0.13, x, 0, 0.37);
  return (m, t, o) => {
    const a = m.trace[Math.floor((t % 4) * 50)];
    horn.rotation.z = a;
    last.rotation.z = a + Math.PI / 30;
    first.rotation.z = -a * 2.5 + Math.PI / 30;
    second.rotation.z = -a * 2.5;
    pinion.rotation.z = a * 6.25;
    horn.position.z = 1.29 + o * 1.04;
    train.position.z = motor.position.z = 0.39 * o;
    pcb.position.z = -o * 0.78;
    cover.position.y = -o * 1.63;
  };
}
