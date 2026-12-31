import { board, box, metal, plastic, INK, disk, ring, chip, bolt } from './kit';
import { bridge } from '../physics';

export default function hBridge(root, part) {
  const pcb = part(root, 'Power rails', 'The red rail feeds the switches. The blue rail returns current to the supply.');
  board(pcb, 3.73, 2.95);
  for (const s of [-1, 1]) {
    box(pcb, metal(s === 1 ? INK.red : INK.blue), 2.96, 0.12, 0.055, 0, 1.15 * s, 0.09);
    bolt(pcb, -1.45, 1.15 * s, 0.13);
    box(pcb, metal(INK.gold), 0.12, 2.31, 0.04, s, 0, 0.08);
  }
  box(pcb, metal(INK.gold), 2, 0.095, 0.04, 0, 0, 0.09);
  const switches = ['Upper left', 'Lower left', 'Upper right', 'Lower right'].map((name, i) => {
    const high = i % 2 === 0;
    const q = part(
      root,
      name,
      high
        ? 'This transistor connects one motor wire to power. Green means on. Red flags a short.'
        : 'This transistor connects one wire to the return rail. Never turn both switches in a column on together.',
      i < 2 ? -1 : 1,
      high ? 0.63 : -0.63
    );
    chip(q, 0.49, 0.58, 4);
    const led = disk(q, plastic(), 0.09, 0.04, 0, 0, 0.12);
    return { q, led };
  });
  const motor = part(
    root,
    'Motor winding',
    'Orange dots trace the current path during each on interval. Coil current can keep flowing during the off interval.'
  );
  ring(motor, metal(), 0.49, 0.35, 0.23);
  disk(motor, metal(INK.dark), 0.33, 0.21);
  for (let i = 0; i < 5; i++) box(motor, metal(INK.copper), 0.07, 0.44, 0.1, 0.12 * (i - 2), 0, 0.12);
  const flow = Array.from({ length: 5 }, () => disk(root, plastic(INK.accent), 0.058, 0.06));
  return (m, t, o) => {
    const phase = ((t * m.hz) / 1000) % 1;
    const state = bridge(m.v, m.duty, m.direction, m.fault, phase);
    switches.forEach(({ q, led }, i) => {
      q.position.z = 0.21 + o * 0.56;
      led.material.color.set(state.switches[i] ? (state.short && i < 2 === m.direction > 0 ? INK.red : INK.green) : INK.dark);
    });
    motor.position.z = 0.26 + o * 1.22;
    flow.forEach((dot, i) => {
      dot.visible = phase < m.duty && !state.short;
      const path = ((phase / (m.duty || 1) + i / flow.length) % 1) * 4.3;
      const x = m.direction * Math.max(-1, Math.min(1, path - 2.15));
      const y = path < 1.15 ? 1.15 - path : Math.min(0, 3.15 - path);
      dot.position.set(x, y, motor.position.z + 0.23);
    });
  };
}
