import React, { createContext, useContext } from 'react';

/** 'new' (I am learning) or 'experienced' (I know my way). The same choice as in the software half, kept in localStorage.reader. */
export const LevelContext = createContext('new');
export const useLevel = () => useContext(LevelContext);

export const Slider = ({ label, value, onChange, min, max, step = 1, unit = '', hint }) => (
  <label className="block text-sm">
    <span className="flex items-baseline justify-between gap-3"><span className="text-soft">{label}</span><span className="tabular-nums">{Number(value).toLocaleString('en', { maximumFractionDigits: 3 })}{unit && ` ${unit}`}</span></span>
    <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} className="mt-1 w-full accent-orange-600" />
    {hint && <span className="block text-xs text-faint">{hint}</span>}
  </label>
);

export const Reading = ({ label, value, unit, tone }) => (
  <div className="min-w-0"><dt className="truncate text-xs text-faint">{label}</dt><dd className={`truncate text-lg tabular-nums ${tone || 'text-ink'}`}>{value}{unit && <span className="ml-1 text-xs text-soft">{unit}</span>}</dd></div>
);

export function Readings({ values }) {
  return <dl className="flex flex-wrap gap-x-6 gap-y-1">
    {values.map(([label, value, unit]) => <Reading key={label} label={label} value={value} unit={unit} />)}
  </dl>;
}

export function Jump({ code, bench }) {
  const target = code ? 'lab-code' : 'lab-scene';
  return <button type="button" className={`link text-sm ${bench ? 'lg:hidden' : 'xl:hidden'}`} onClick={() => {
    const el = document.getElementById(target);
    el.focus({ preventScroll: true });
    el.scrollIntoView();
  }}>{code ? 'Edit code' : bench ? 'View circuit' : 'View robot'}</button>;
}
