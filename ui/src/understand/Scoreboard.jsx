import React, { useEffect, useState } from 'react';
import { ErrorNote } from '../coding/ui';
import { request } from '../coding/api';

const pct = (a, b) => (b ? `${Math.round((100 * a) / b)}%` : '-');

/** How good the checks are, measured. The numbers come from bench/run.py, which anyone can run again. */
export default function Scoreboard() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => { request('/api/v1', 'GET', '/scoreboard').then(setData).catch((e) => setError(e.message)); }, []);
  if (error) return <div className="mx-auto max-w-3xl"><ErrorNote>{error}</ErrorNote></div>;
  if (!data) return null;
  const sum = (key) => data.known.reduce((n, r) => n + r[key], 0);
  const { real, model, own } = data;
  return (
    <div className="mx-auto max-w-3xl space-y-12">
      <header>
        <h1 className="text-3xl font-bold tracking-tight">How good are the checks?</h1>
        <p className="mt-3 text-lg leading-relaxed text-soft">Measured on bugs where the right answer is known. No model took part, so this costs no tokens, and anyone can measure it again.</p>
        <dl className="mt-8 grid gap-px overflow-hidden rounded-xl border border-line bg-line sm:grid-cols-3">
          {[[pct(sum('caught'), sum('bugs')), `of ${sum('bugs')} known bugs caught`], [`${sum('alarms')}`, `false alarms on ${sum('rewrites')} harmless rewrites`], [`${sum('wrong_proofs')}`, 'times “the same for every input” was wrong']].map(([n, text]) => (
            <div key={text} className="bg-card p-5"><dd className="text-3xl font-semibold tabular-nums">{n}</dd><dt className="mt-1 text-sm text-soft">{text}</dt></div>))}
        </dl>
      </header>

      <section>
        <h2 className="text-xl font-semibold">By language</h2>
        <div className="mt-4 overflow-x-auto"><table className="w-full min-w-[30rem] text-left text-sm">
          <thead className="text-xs text-faint"><tr><th className="pb-2 font-medium">Language</th><th className="pb-2 font-medium">Bugs caught</th><th className="w-1/3 pb-2 font-medium"><span className="sr-only">Share</span></th><th className="pb-2 text-right font-medium">False alarms</th></tr></thead>
          <tbody>{data.known.map((r) => (
            <tr key={r.language} className="border-t border-line"><td className="py-2.5 font-medium">{r.language}</td><td className="py-2.5 tabular-nums">{r.caught} of {r.bugs}</td>
              <td className="py-2.5 pr-6"><span className="block h-2 rounded-full bg-zinc-800"><span className="block h-2 rounded-full bg-emerald-500" style={{ width: pct(r.caught, r.bugs) }} /></span></td><td className="py-2.5 text-right tabular-nums">{r.alarms} of {r.rewrites}</td></tr>))}</tbody>
        </table></div>
        <p className="mt-3 text-sm leading-relaxed text-soft">The bugs are from <a className="link" href="https://huggingface.co/datasets/bigcode/humanevalpack" target="_blank" rel="noreferrer">HumanEvalPack</a>: small programs in which a person put one mistake. They are easier than most bugs in real projects, and the checks were improved with these programs in view. Expect less on code they have never seen.</p>
      </section>

      {own && (
        <section>
          <h2 className="text-xl font-semibold">On our own code</h2>
          <p className="mt-3 leading-relaxed text-soft">{own.planted} mistakes were planted in the code of this app, one at a time. Harder than the list above: these functions are full of databases, files and libraries that nobody can compute.</p>
          <ul className="mt-4 space-y-3 leading-relaxed">
            <li><b className="font-semibold">{own.caught} of {own.planted}</b> were shown as a difference, with an input.</li>
            <li><b className="font-semibold">{own.unclear}</b> were answered with “could not be checked”. No help, but no false comfort either.</li>
            <li><b className="font-semibold">{own.missed}</b> were missed: the inputs that were tried showed no difference.</li>
            <li><b className="font-semibold">{own.wrong_proofs}</b> were called “the same for every input”. The first time we measured this it was 5 of 300. An independent reviewer then found more ways to fool it, and its 140 cases are part of our tests now.</li>
          </ul>
        </section>)}

      {real && (
        <section>
          <h2 className="text-xl font-semibold">On real projects</h2>
          <p className="mt-3 leading-relaxed text-soft">{real.commits} commits from {real.repos.join(', ')} were checked, {real.functions} changed functions in all.</p>
          <ul className="mt-4 space-y-3 leading-relaxed">
            <li><b className="font-semibold">{real.fixes_noticed} of {real.fixes}</b> bug fixes were noticed when they were taken back out: the checks showed an input that behaves differently.</li>
            <li><b className="font-semibold">{real.stopped.length} of {real.commits}</b> commits that the maintainers accepted would have been stopped.{real.stopped.length > 0 && <details className="mt-2 text-sm text-soft"><summary className="cursor-pointer">Which ones</summary><ul className="mt-2 space-y-2">{real.stopped.map((s) => <li key={s.commit}>{s.repo} <code>{s.commit}</code> {s.subject}<br /><span className="text-faint">{s.blockers[0]}</span></li>)}</ul></details>}</li>
            <li><b className="font-semibold">{real.unclear} of {real.functions}</b> functions could not be checked this way. {real.proven_same} were proven to do the same as before.</li>
          </ul>
        </section>)}

      <section>
        <h2 className="text-xl font-semibold">Against a model alone</h2>
        {model ? (
          <div className="mt-4 overflow-x-auto"><table className="w-full min-w-[30rem] text-left text-sm">
            <thead className="text-xs text-faint"><tr><th className="pb-2 font-medium">{model.model}</th><th className="pb-2 font-medium">Bugs found</th><th className="pb-2 font-medium">False alarms</th><th className="pb-2 text-right font-medium">Tokens</th></tr></thead>
            <tbody>{[['diff_only', 'Reads the change'], ['with_facts', 'Also gets what was computed']].map(([k, name]) => <tr key={k} className="border-t border-line"><td className="py-2.5 font-medium">{name}</td><td className="py-2.5 tabular-nums">{model[k].hits} of {model[k].bugs}</td><td className="py-2.5 tabular-nums">{model[k].alarms} of {model[k].clean}</td><td className="py-2.5 text-right tabular-nums">{model[k].tokens.toLocaleString()}</td></tr>)}</tbody>
          </table></div>) : <p className="mt-3 leading-relaxed text-soft">Not measured yet, because it spends the tokens of whoever runs it. With a model connected in the terminal: <code>python -m bench.run --model 40</code></p>}
      </section>

      <section>
        <h2 className="text-xl font-semibold">What this cannot tell you</h2>
        <ul className="mt-3 list-disc space-y-2 pl-5 leading-relaxed text-soft">
          <li>Whether a difference was wanted. It shows the difference and asks you.</li>
          <li>What a database, a service or a library really answers. Those are treated as unknown but steady: the same question gets the same answer in both versions.</li>
          <li>Timing, several things at once, memory and speed.</li>
        </ul>
        <p className="mt-4 text-sm text-faint">Measured on {data.measured}. Run it yourself: <code>python -m bench.run</code></p>
      </section>
    </div>
  );
}
