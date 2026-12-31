import { board, ring, disk, box, metal, plastic, INK, chip, group } from './kit';

export default function ultrasonic(root, part) {
  const pcb = part(root, 'Timer', 'The board starts a clock when it sends the sound. The echo stops the clock.', -1.62);
  pcb.rotation.y = Math.PI / 2;
  board(pcb, 1.84, 1.02, INK.blue);
  chip(pcb, 0.33, 0.52, 4, 0, 0, -0.14);
  const cans = [-1, 1].map((s) => {
    const can = part(
      pcb,
      s < 0 ? 'Transmitter' : 'Receiver',
      s < 0 ? 'This thin plate vibrates to make a short burst of sound.' : 'The returning sound flexes this plate and produces a small voltage.',
      s * 0.47
    );
    ring(can, metal(), 0.4, 0.34, 0.55);
    disk(can, plastic(), 0.33, 0.04, 0, 0, 0.19);
    for (let i = -4; i <= 4; i++) box(can, metal(), 0.018, 2 * Math.sqrt(0.104 - i * i * 0.0049), 0.022, i * 0.07, 0, 0.24, 0);
    return can;
  });
  const target = part(root, 'Reflector', 'A flat surface facing the sensor sends sound back. Soft cloth absorbs it.');
  box(target, metal(INK.steel), 0.12, 1.57, 2.25);
  const pulse = group(root);
  ring(pulse, plastic(INK.accent), 0.3, 0.27, 0.04).rotation.y = Math.PI / 2;
  return (m, t, o) => {
    cans.forEach((can) => {
      can.position.z = 0.35 + o * 0.59;
    });
    pcb.position.x = -1.62 - o * 0.59;
    const gap = 0.19 + (3.02 * m.cm) / 300;
    target.position.x = -0.95 + gap + 0.06;
    const f = (t / (200 * m.time)) % 1;
    pulse.position.set(-0.95 + gap * (1 - Math.abs(2 * f - 1)), 0, 0.47 * (1 - 2 * f));
  };
}
