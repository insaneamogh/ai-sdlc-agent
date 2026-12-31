// Makes small web copies of robot models from MuJoCo Menagerie. Run once; the result is in public/robots.
// npm i --no-save meshoptimizer && node scripts/robots.mjs <folder with mujoco_menagerie>
import { mkdirSync, readFileSync, readdirSync, writeFileSync, copyFileSync } from 'node:fs';
import { basename, join } from 'node:path';
import { MeshoptSimplifier } from 'meshoptimizer';

const from = process.argv[2];
const to = new URL('../public/robots/', import.meta.url).pathname;
await MeshoptSimplifier.ready;

function readStl(b) {
  const n = b.readUInt32LE(80);
  const out = [];
  for (let i = 0; i < n; i += 1) for (let v = 0; v < 3; v += 1) for (let k = 0; k < 3; k += 1) out.push(b.readFloatLE(84 + i * 50 + 12 + v * 12 + k * 4));
  return out;
}
function readObj(text) {
  const points = [];
  const out = [];
  for (const line of text.split('\n')) {
    const [kind, ...rest] = line.trim().split(/\s+/);
    if (kind === 'v') points.push(rest.slice(0, 3).map(Number));
    if (kind === 'f') { const at = rest.map((r) => points[Number(r.split('/')[0]) - 1]); for (let i = 2; i < at.length; i += 1) out.push(...at[0], ...at[i - 1], ...at[i]); }
  }
  return out;
}
/** Triangles with shared corners, so that the simplifier can see the surface. */
function weld(soup) {
  const seen = new Map();
  const points = [];
  const index = [];
  for (let i = 0; i < soup.length; i += 3) {
    const key = `${soup[i].toFixed(6)},${soup[i + 1].toFixed(6)},${soup[i + 2].toFixed(6)}`;
    if (!seen.has(key)) { seen.set(key, points.length / 3); points.push(soup[i], soup[i + 1], soup[i + 2]); }
    index.push(seen.get(key));
  }
  return [new Float32Array(points), new Uint32Array(index)];
}
function writeStl(file, points, index) {
  const n = index.length / 3;
  const b = Buffer.alloc(84 + n * 50);
  b.writeUInt32LE(n, 80);
  for (let i = 0; i < n; i += 1) for (let v = 0; v < 3; v += 1) for (let k = 0; k < 3; k += 1) b.writeFloatLE(points[index[i * 3 + v] * 3 + k], 84 + i * 50 + 12 + v * 12 + k * 4);
  writeFileSync(file, b);
  return n;
}

for (const [folder, name, xml, limit] of [['trs_so_arm100', 'arm', 'so_arm100.xml', 2600], ['bitcraze_crazyflie_2', 'drone', 'cf2.xml', 2600], ['unitree_go1', 'dog', 'go1.xml', 5000]]) {
  mkdirSync(join(to, name), { recursive: true });
  let text = readFileSync(join(from, folder, xml), 'utf8').replace(/<keyframe>[\s\S]*?<\/keyframe>/, '').replace(/<camera [^>]*\/>/g, '').replace(/meshdir="[^"]*"/, '');
  if (name === 'drone') { // 32 small collision shapes, of which a hover needs one
    text = text.replace(/\s*<mesh file="cf2_collision_\d+\.obj"\/>/g, '').replace(/\s*<geom mesh="cf2_collision_\d+" class="collision"\/>/g, '')
      .replace('<site name="imu"/>', '<geom name="hull" class="collision" type="box" size="0.046 0.046 0.014" pos="0 0 0.004"/>\n      <site name="imu"/>').replace('<geom group="3" type="mesh"/>', '<geom group="3"/>').replace(/\.obj"/g, '.stl"');
  }
  let before = 0;
  let after = 0;
  for (const file of readdirSync(join(from, folder, 'assets'))) {
    const used = file.replace(/\.obj$/, '.stl');
    if (!text.includes(used)) continue;
    const raw = readFileSync(join(from, folder, 'assets', file));
    const [points, index] = weld(file.endsWith('.obj') ? readObj(raw.toString()) : readStl(raw));
    const [small] = index.length / 3 > limit ? MeshoptSimplifier.simplify(index, points, 3, limit * 3, 0.02, ['LockBorder']) : [index];
    before += raw.length;
    after += 84 + writeStl(join(to, name, used), points, small) * 50;
  }
  text = `<!-- From MuJoCo Menagerie (${folder}), see LICENSE. Changed for the web: fewer triangles, no cameras or keyframes${name === 'drone' ? ', one collision box' : ''}. -->\n${text}`;
  writeFileSync(join(to, name, 'robot.xml'), text);
  copyFileSync(join(from, folder, 'LICENSE'), join(to, name, 'LICENSE'));
  writeFileSync(join(to, name, 'files.json'), JSON.stringify(readdirSync(join(to, name)).filter((f) => f.endsWith('.stl'))));
  console.log(basename(folder), `${Math.round(before / 1000)} kB -> ${Math.round(after / 1000)} kB`);
}
