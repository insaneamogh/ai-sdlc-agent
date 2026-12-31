import { disk, ring, metal, plastic, glass, box, wire, INK, group, chip } from './kit';
import { turn } from '../physics';

export default function battery(root, part) {
  const cell = part(root, 'Cells', 'Two nominal 3.7 V cells in series add their voltages. The same current passes through both.');
  const roll = part(root, 'Electrodes', 'A thin insulating sheet keeps the two coated foils apart. Ions move through it inside the cell.');
  const bus = part(root, 'Series link', 'A nickel strip joins the positive end of one cell to the negative end of the next.');
  const pcb = part(
    root,
    'Protection',
    'A protection circuit can disconnect a pack if voltage or current goes outside its limits. This estimate assumes it stays connected.'
  );
  for (const s of [-1, 1]) {
    const can = group(cell, s * 0.56);
    can.rotation.x = (s * Math.PI) / 2;
    ring(can, s > 0 ? glass(INK.blue, 0.45) : plastic(INK.blue), 0.51, 0.47, 3.41, 0, 0, 0, 0.55, 5.8);
    for (const end of [-1, 1]) disk(can, metal(), 0.5, 0.08, 0, 0, end * 1.73);
    disk(can, metal(), 0.26, 0.07, 0, 0, 1.79);
    ring(can, plastic(INK.red), 0.46, 0.28, 0.032, 0, 0, 1.78);
    const core = group(roll, s * 0.56);
    core.rotation.x = (s * Math.PI) / 2;
    for (let i = 0; i < 7; i++)
      ring(core, metal(i % 2 ? INK.steel : INK.copper), 0.445 - i * 0.053, 0.41 - i * 0.053, 3.25 - i * 0.086, 0, 0, 0, 0.16 * i, turn - 0.1);
  }
  bus.userData.anchor = group(bus, 0, 1.84);
  box(bus, metal(), 1.38, 0.048, 0.34, 0, 1.84);
  box(pcb, plastic(INK.board), 1.83, 0.11, 0.74);
  chip(pcb, 0.48, 0.46, 4, 0, 0.12, 0).rotation.x = -Math.PI / 2;
  for (const s of [-1, 1])
    wire(
      pcb,
      plastic(s > 0 ? INK.red : INK.dark),
      [
        [s * 0.61, 0, 0],
        [s * 0.51, -0.23, 0.25],
        [s * 0.34, -0.51, 0.38],
      ],
      0.05
    );
  return (m, t, o) => {
    roll.position.z = 1.2 * o;
    cell.position.z = -0.46 * o;
    bus.position.y = o * 0.47;
    pcb.position.y = -1.93 - 0.31 * o;
    pcb.userData.status = m.i > m.limit ? 'Above rating' : 'Within current rating';
  };
}
