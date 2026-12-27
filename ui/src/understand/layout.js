// Places the files of a project on a plane, in two ways. Both are worked out once and are the same every time.
import { folderOf } from './parts';

export const PILL = { w: 172, h: 28, gap: 6 };
const BOX = { pad: 10, head: 24, gap: 18 };
const FRONT = ['ui', 'api', 'logic', 'data'];
const BACK = ['tests', 'setup', 'docs'];

const mean = (xs) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);

/** Columns by layer, folders as boxes. Reads from left to right: screen, ways in, work, data. */
export function columns(nodes, links) {
  const near = new Map(nodes.map((n) => [n.id, []]));
  links.forEach((l) => { near.get(l.a)?.push(l.b); near.get(l.b)?.push(l.a); });
  const spot = {};
  const boxes = [];
  const regions = [];

  const layerBoxes = (layer) => {
    const folders = new Map();
    nodes.filter((n) => n.layer === layer).forEach((n) => {
      const key = n.table ? 'Tables' : n.group ? n.parent : folderOf(n.path) || '/';
      if (!folders.has(key)) folders.set(key, []);
      folders.get(key).push(n);
    });
    // Next to what they are connected with in the columns before, so that links cross less.
    const height = (n) => mean(near.get(n.id).map((id) => spot[id]?.y).filter((y) => y !== undefined));
    return [...folders].map(([name, items]) => {
      const sorted = items.map((n) => [height(n) ?? 1e6, n]).sort((a, b) => a[0] - b[0] || (a[1].path < b[1].path ? -1 : 1)).map((x) => x[1]);
      return { name, layer, items: sorted, order: mean(items.map(height).filter((y) => y !== null)) ?? 1e6, h: BOX.head + BOX.pad + items.length * (PILL.h + PILL.gap) + 4 };
    }).sort((a, b) => a.order - b.order || (a.name < b.name ? -1 : 1));
  };

  const row = (layers, top, target, maxWidth) => {
    let x = 0;
    let bottom = top;
    let y0 = top;
    layers.forEach((layer) => {
      const found = layerBoxes(layer);
      if (!found.length) return;
      const w = PILL.w + BOX.pad * 2;
      const total = found.reduce((s, b) => s + b.h + BOX.gap, 0);
      const k = Math.max(1, Math.min(found.length, Math.ceil(total / Math.max(target, Math.max(...found.map((b) => b.h))))));
      const width = k * (w + BOX.gap) - BOX.gap;
      if (x && x + width > maxWidth) { x = 0; y0 = bottom + 60; }
      const ends = Array(k).fill(y0 + 34);
      found.forEach((b) => {
        const c = ends.indexOf(Math.min(...ends));
        const bx = x + c * (w + BOX.gap);
        const by = ends[c];
        boxes.push({ ...b, x: bx, y: by, w });
        b.items.forEach((n, i) => { spot[n.id] = { x: bx + BOX.pad + PILL.w / 2, y: by + BOX.head + i * (PILL.h + PILL.gap) + PILL.h / 2 + 4 }; });
        ends[c] += b.h + BOX.gap;
      });
      const end = Math.max(...ends) - BOX.gap;
      regions.push({ layer, x, y: y0, w: width, h: end - y0 });
      bottom = Math.max(bottom, end);
      x += width + 90;
    });
    return bottom;
  };
  const heights = FRONT.map((l) => nodes.filter((n) => n.layer === l).length * (PILL.h + PILL.gap));
  const target = Math.min(1100, Math.max(420, Math.sqrt(heights.reduce((a, b) => a + b, 0) * 230)));
  const bottom = row(FRONT, 0, target, Infinity);
  const across = Math.max(900, ...regions.map((r) => r.x + r.w));
  row(BACK, regions.length ? bottom + 70 : 0, target * 0.6, across + 200);
  return { spot, boxes, regions };
}

/** Everything pulls and pushes until it rests: what belongs together ends up together. */
export function galaxy(nodes, links) {
  const n = nodes.length;
  const at = new Map(nodes.map((x, i) => [x.id, i]));
  const order = [...FRONT, ...BACK];
  const px = new Float64Array(n);
  const py = new Float64Array(n);
  const vx = new Float64Array(n);
  const vy = new Float64Array(n);
  const spread = 60 * Math.sqrt(n);
  nodes.forEach((x, i) => {
    const angle = (order.indexOf(x.layer) / order.length) * Math.PI * 2 + (i % 17) / 14;
    const far = spread * (0.35 + ((i * 7919) % 100) / 160);
    px[i] = Math.cos(angle) * far;
    py[i] = Math.sin(angle) * far * 0.7;
  });
  const pairs = links.map((l) => [at.get(l.a), at.get(l.b)]).filter(([a, b]) => a !== undefined && b !== undefined);
  const degree = new Float64Array(n);
  pairs.forEach(([a, b]) => { degree[a] += 1; degree[b] += 1; });
  const rounds = n > 250 ? 140 : 260;
  for (let r = 0; r < rounds; r += 1) {
    const heat = 1 - r / rounds;
    for (let i = 0; i < n; i += 1) {
      for (let j = i + 1; j < n; j += 1) {
        const dx = px[i] - px[j];
        const dy = py[i] - py[j];
        const d2 = dx * dx + dy * dy + 40;
        if (d2 > 360_000) continue;
        const push = 5200 / d2;
        vx[i] += dx * push * 0.03; vy[i] += dy * push * 0.03;
        vx[j] -= dx * push * 0.03; vy[j] -= dy * push * 0.03;
      }
      vx[i] -= px[i] * 0.004; vy[i] -= py[i] * 0.007;
    }
    pairs.forEach(([a, b]) => {
      const dx = px[b] - px[a];
      const dy = py[b] - py[a];
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const pull = ((d - 90) / d) * 0.05 / Math.sqrt(Math.min(degree[a], degree[b]) || 1);
      vx[a] += dx * pull; vy[a] += dy * pull; vx[b] -= dx * pull; vy[b] -= dy * pull;
    });
    for (let i = 0; i < n; i += 1) {
      const speed = Math.hypot(vx[i], vy[i]);
      const cap = 4 + 40 * heat;
      const k = speed > cap ? cap / speed : 1;
      px[i] += vx[i] * k; py[i] += vy[i] * k;
      vx[i] *= 0.6; vy[i] *= 0.6;
    }
  }
  const spot = {};
  nodes.forEach((x, i) => { spot[x.id] = { x: px[i], y: py[i], r: 5 + Math.min(17, Math.sqrt(degree[i]) * 3.2) }; });
  return { spot, boxes: [], regions: [] };
}

export function bounds(spot, boxes, regions) {
  const xs = [];
  const ys = [];
  Object.values(spot).forEach((p) => { const w = p.r ? p.r + 30 : PILL.w / 2; xs.push(p.x - w, p.x + w); ys.push(p.y - 24, p.y + 24); });
  [...boxes, ...regions].forEach((b) => { xs.push(b.x, b.x + b.w); ys.push(b.y - 6, b.y + b.h); });
  if (!xs.length) return { x: 0, y: 0, w: 100, h: 100 };
  const x = xs.reduce((a, b) => Math.min(a, b));
  const y = ys.reduce((a, b) => Math.min(a, b));
  return { x, y, w: xs.reduce((a, b) => Math.max(a, b)) - x, h: ys.reduce((a, b) => Math.max(a, b)) - y };
}
