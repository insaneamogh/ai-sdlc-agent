import React, { useEffect, useRef, useState } from 'react';

const COLOURS = ['#e76624', '#338ced', '#00a888', '#c98500'];

function extrema(points, x) {
  const out = [];
  for (let i = 0; i < points.length;) {
    const column = Math.floor(x(points[i][0]));
    let min = i, max = i;
    do {
      if (points[i][1] < points[min][1]) min = i;
      if (points[i][1] >= points[max][1]) max = i;
      i++;
    } while (i < points.length && Math.floor(x(points[i][0])) === column);
    out.push(points[Math.min(min, max)]);
    if (min !== max) out.push(points[Math.max(min, max)]);
  }
  return out;
}

/** Curves over time: { name: [[seconds, value], ...] }. Draws what plot() was given. */
export default function Plot({ curves, height = 130, unit = 's' }) {
  const all = [...curves].filter(([, p]) => p.length > 1);
  const svg = useRef(null);
  const [W, setWidth] = useState(600);
  const visible = all.length > 0;
  useEffect(() => {
    if (!visible || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(1, Math.round(entry.contentRect.width))));
    observer.observe(svg.current);
    return () => observer.disconnect();
  }, [visible]);
  if (!visible) return null;
  const t0 = Math.min(...all.map(([, p]) => p[0][0]));
  const t1 = Math.max(...all.map(([, p]) => p[p.length - 1][0]), t0 + 0.5);
  let low = Infinity;
  let high = -Infinity;
  all.forEach(([, p]) => p.forEach(([, v]) => { low = Math.min(low, v); high = Math.max(high, v); }));
  if (high - low < 1e-6) { low -= 1; high += 1; }
  const H = height;
  const x = (t) => ((t - t0) / (t1 - t0)) * W;
  const y = (v) => H - 6 - ((v - low) / (high - low)) * (H - 12);
  const say = (v) => Number(v.toPrecision(3));
  return (
    <figure className="min-w-0">
      <figcaption className="mb-1 flex flex-wrap gap-x-4 text-xs text-soft">{all.map(([name, p], i) => <span key={name} className="inline-flex items-center gap-1.5"><span aria-hidden className="h-0.5 w-3" style={{ background: COLOURS[i % 4] }} />{name} <span className="tabular-nums text-ink">{say(p[p.length - 1][1])}</span></span>)}</figcaption>
      <div className="flex gap-2">
        <div className="flex w-10 shrink-0 flex-col justify-between text-right text-[10px] tabular-nums text-faint"><span>{say(high)}</span><span>{say(low)}</span></div>
        <svg ref={svg} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="w-full rounded-md bg-sunk" style={{ height }} role="img" aria-label={`Curves of ${all.map(([n]) => n).join(', ')} over time`}>
          {low < 0 && high > 0 && <line x1="0" x2={W} y1={y(0)} y2={y(0)} stroke="#52525b" strokeDasharray="3 3" vectorEffect="non-scaling-stroke" />}
          {all.map(([name, p], i) => <polyline key={name} fill="none" stroke={COLOURS[i % 4]} strokeWidth="1.6" vectorEffect="non-scaling-stroke" points={extrema(p, x).map(([t, v]) => `${x(t).toFixed(1)},${y(v).toFixed(1)}`).join(' ')} />)}
        </svg>
      </div>
      <p className="mt-0.5 pl-12 text-[10px] tabular-nums text-faint">{say(t0)} to {say(t1)} {unit}</p>
    </figure>
  );
}
