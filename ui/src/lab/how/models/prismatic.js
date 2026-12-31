import { box, disk, metal, INK, bolt } from './kit';

export default function prismatic(root, part) {
  const rail = part(root, 'Guide rail', 'Two hardened rods let the carriage slide but stop it turning.');
  const ends = part(root, 'End stops', 'These blocks keep the carriage from running off the guide.');
  for (const s of [-1, 1]) {
    disk(rail, metal(), 0.09, 3.86, 0, s * 0.38).rotation.z = Math.PI / 2;
    box(ends, metal(INK.dark), 0.28, 1.36, 0.63, s * 1.94);
    for (const y of [-0.4, 0.4]) bolt(ends, s * 1.94, y, 0.33);
  }
  const car = part(root, 'Carriage', 'Sleeves slide over both rods. The steeper the rail, the harder the drive must push uphill.');
  box(car, metal(INK.blue), 0.8, 1.19, 0.28, 0, 0, 0.23);
  for (const y of [-0.38, 0.38]) {
    disk(car, metal(INK.dark), 0.8 / 4, 0.8, 0, y).rotation.z = Math.PI / 2;
    for (const x of [-0.26, 0.26]) bolt(car, x, y, 0.38);
  }
  const weight = part(car, 'Payload', 'The rail supports part of the weight. On a vertical rail the drive must hold all of it.');
  box(weight, metal(INK.gold), 0.62, 0.48, 0.46);
  return (m, t, o) => {
    root.rotation.z = m.tilt;
    rail.position.z = -o * 0.52;
    car.position.set((m.position - 0.1) * 14, 0, o * 0.37);
    weight.position.z = 0.62 + o * 0.47;
    weight.scale.z = 0.55 + m.mass * 0.43;
  };
}
