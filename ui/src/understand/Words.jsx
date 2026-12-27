import React from 'react';

/** A sentence in which `names` are set as code. */
export default function Words({ children }) {
  return String(children).split(/(`[^`]+`)/).map((part, i) => (part.startsWith('`') && part.length > 2 ? <code key={i} className="break-words rounded bg-sunk px-1 py-0.5 font-mono text-[0.88em]">{part.slice(1, -1)}</code> : part));
}
