import { box, ring, metal, plastic, glass, INK, rod, disk } from './kit';

export default function camera(root, part) {
  const pin = part(root, 'Pinhole', 'Only rays through this small opening make the image. Rays cross here, so the image flips.');
  ring(pin, metal(INK.dark), 0.55, 0.046, 0.065).rotation.y = Math.PI / 2;
  const barrel = part(root, 'Barrel', 'A dark housing keeps stray light away from the sensor.');
  ring(barrel, glass(INK.blue, 0.35), 0.58, 0.54, 1, 0, 0, 0, 0.5, 5.9).rotation.y = Math.PI / 2;
  const sensor = part(root, 'Sensor', 'Light lands on tiny squares called pixels. The sensor here is 6.4 mm wide.');
  box(sensor, plastic(INK.board), 0.075, 1.07, 1.08);
  box(sensor, metal(INK.blue), 0.018, 0.768, 0.73, -0.049);
  for (let i = 0; i < 12; i++) box(sensor, metal(INK.gold), 0.085, 0.025, 0.05, 0, 0.07 * i - 0.39, 0.48);
  const object = part(root, 'Object', 'Orange marks a point in the scene. The two blue lines show the edges of the view.');
  disk(object, plastic(INK.accent), 0.095, 0.13);
  const image = disk(root, plastic(INK.accent), 0.05, 0.03);
  image.rotation.y = Math.PI / 2;
  const ray = rod(root, plastic(INK.accent), 0.012);
  const edges = [-1, 1].map(() => rod(root, glass(INK.blue, 0.75), 0.009));
  return (m, t, o) => {
    const x = m.z * 0.68,
      y = m.x * 0.68,
      f = m.mm * 0.12;
    root.position.x = (x - f) / 2;
    barrel.position.set(f / 2, 0, -o * 0.98);
    barrel.scale.z = f;
    object.position.set(-x, y, 0);
    sensor.position.x = f + 0.06;
    image.visible = m.visible;
    image.position.set(f - 0.01, m.image * 120, 0);
    const end = m.visible ? f : (0.384 * x) / Math.abs(y);
    ray([-x, y, 0], [end, (-end * y) / x, 0]);
    const extent = Math.min(x, (1.22 * f) / 0.384);
    edges.forEach((edge, i) => edge([-extent, ((i ? 1 : -1) * 0.384 * extent) / f, 0], [f, (i ? -1 : 1) * 0.384, 0]));
  };
}
