import { disk, box, metal, plastic, INK, ring, board } from './kit';
import { turn } from '../physics';

export default function encoder(root, part) {
  const wheel = part(
    root,
    'Slotted disc',
    'The 24 gaps pass light once each per turn. The two readers see each gap at slightly different times.'
  );
  disk(wheel, metal(INK.dark), 0.94, 0.08);
  disk(wheel, metal(), 0.21, 1.4);
  ring(wheel, metal(), 1.41, 1.35, 0.07);
  for (let i = 0; i < 24; i++) ring(wheel, metal(), 1.34, 0.93, 0.07, 0, 0, 0, (i * turn) / 24, ((i + 0.5) * turn) / 24);
  box(wheel, plastic(INK.accent), 0.62, 0.07, 0.04, 0.55, 0, 0.06);
  const base = part(root, 'Light source', 'Light crosses the disc through a gap. Dirt can block it just like a solid spoke.');
  board(base, 3.22, 3.02);
  const sensors = ['A', 'B'].map((s, i) => {
    const a = (turn * (5.125 + i * 1.25)) / 24;
    const x = 1.16 * Math.cos(a),
      y = 1.16 * Math.sin(a);
    disk(base, plastic(INK.red), 0.08, 0.35, x, y, 0.23);
    const reader = part(
      root,
      'Reader ' + s,
      i
        ? 'B lags A by a quarter of a cycle in forward motion. Reversing the disc swaps their order.'
        : 'This light detector gives a high or low signal. Both edges count.',
      x,
      y
    );
    box(reader, plastic(), 0.33, 0.4, 0.23);
    const lamp = disk(reader, plastic(), 0.09, 0.05, 0, 0, 0.14);
    return { reader, lamp };
  });
  return (m, t, o) => {
    const progress = (t % 3) / 3;
    wheel.rotation.z = m.trueAngle * progress;
    base.position.z = -0.5 - 0.85 * o;
    const state = m.samples[Math.round(progress * Math.abs(m.edges))];
    sensors.forEach(({ reader, lamp }, i) => {
      reader.position.z = 0.19 + o * 0.94;
      lamp.material.color.set(state & (2 >> i) ? INK.green : INK.dark);
    });
  };
}
