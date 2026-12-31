import { ring, disk, metal, glass, plastic, link, INK, bolt } from './kit';

export default function arm(root, part) {
  ring(root, glass(INK.blue, 0.19), 1.8, 0.36, 0.012, 0, 0, -0.31);
  const base = part(root, 'Shoulder', 'The first joint turns the whole arm. The blue band shows all possible tip positions.');
  disk(base, metal(INK.dark), 0.33, 0.33);
  link(base, 1.08);
  bolt(base, 0, 0, 0.19);
  const elbow = part(base, 'Elbow', 'The second angle is measured from the first link. Folding it back sets the inner edge of the band.', 1.08);
  link(elbow, 0.72, INK.steel);
  bolt(elbow, 0, 0, 0.13);
  const tip = part(
    root,
    'Target',
    'Orange marks the requested point. If the arm cannot reach it, the links fold back and the marker turns red.'
  );
  const dot = disk(tip, plastic(INK.accent), 0.11, 0.19);
  ring(tip, metal(INK.gold), 0.18, 0.15, 0.05);
  return (m, t, o) => {
    base.rotation.z = m.a ?? 0;
    elbow.rotation.z = m.b ?? Math.PI;
    elbow.position.z = 0.24 + o * 0.54;
    tip.position.set(m.x * 6, m.y * 6, 0.4 + o);
    dot.material.color.set(m.reachable ? INK.accent : INK.red);
  };
}
