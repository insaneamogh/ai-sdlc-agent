import { gear, ring, group, bolt, metal, plastic, INK, box } from './kit';
import { turn, gearAngles } from '../physics';

export default function gears(root, part, mode) {
  const input = part(root, mode ? 'Sun' : 'Pinion', 'The motor drives this 12-tooth wheel. The orange mark shows how far it turns.');
  gear(input, metal(INK.gold), 12, 0.45, 0.34);
  const output = part(
    root,
    mode ? 'Carrier' : 'Driven gear',
    mode
      ? 'The carrier joins the three planet axles. It turns once for every four turns of the sun.'
      : 'This wheel has 36 teeth. Each turn of the pinion moves it by 12 teeth.'
  );
  const support = part(
    root,
    mode ? 'Fixed ring' : 'Axles',
    mode
      ? 'The ring has 36 inward teeth. Bolting it down makes the planets walk around the sun.'
      : 'Fixed pins carry the wheels. Clearance between the teeth gives a little free travel when the drive reverses.'
  );
  const planets = [];
  let large;
  if (mode) {
    support.userData.anchor = group(support, 0, 1.44);
    gear(support, metal(), 36, 1.35, 0.36, 0, 0, 0, true);
    const planet = part(root, 'Planets', 'Each 12-tooth wheel spins on its pin as the pin orbits the sun.');
    for (let i = 0; i < 3; i++) {
      const a = (turn * i) / 3;
      const hub = group(output);
      hub.rotation.z = a;
      box(hub, metal(INK.blue), 1, 0.21, 0.12, 0.46, 0, 0.31);
      bolt(hub, 0.9, 0, 0.39);
      const pivot = group(planet);
      planets.push({ pivot, a, wheel: gear(pivot, plastic(INK.white), 12, 0.45, 0.3, 0.9) });
    }
    ring(output, metal(INK.blue), 0.28, 0.14, 0.14, 0, 0, 0.32);
  } else {
    input.position.x = -1.35;
    output.userData.anchor = group(output, 0.72, 0.46);
    support.userData.anchor = group(support, -1.35, 0, -0.24);
    large = gear(output, metal(INK.blue), 36, 1.35, 0.32, 0.45);
    for (const x of [-1.35, 0.45]) ring(support, metal(), x < 0 ? 0.1 : 0.29, 0.04, 0.64, x);
  }
  return (m, t, o) => {
    const angles = gearAngles(m, t);
    input.rotation.z = angles.input;
    input.position.z = o * 0.88;
    support.position.z = -o * 0.64;
    if (large) large.rotation.z = Math.PI / 36 + angles.output;
    else {
      output.rotation.z = angles.output;
      output.position.z = o * 1.31;
      for (const { pivot, wheel, a } of planets) {
        pivot.rotation.z = a + angles.output;
        wheel.rotation.z = Math.PI / 12 + angles.planetSpin;
      }
    }
  };
}
