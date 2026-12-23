import React, { useState } from 'react';
import { CheckCircle2, MessageSquare, Wrench } from 'lucide-react';
import { fixFindings, postReview } from '../api';
import { Alert, Button, Card, useAction } from './ui';

const SEVERITY = {
  critical: ['Critical', 'bg-red-950 text-red-300 border-red-800'],
  high: ['High', 'bg-orange-950 text-orange-300 border-orange-800'],
  medium: ['Medium', 'bg-yellow-950 text-yellow-300 border-yellow-800'],
  low: ['Low', 'bg-zinc-800 text-zinc-300 border-zinc-700'],
};

/** The few lines of the file around a finding, from the version after the pull request. */
function Excerpt({ run, finding }) {
  const text = run.files.find((f) => f.filepath === finding.path)?.content;
  if (!text || !finding.line) return null;
  const first = Math.max(1, finding.line - 3);
  const lines = text.split('\n').slice(first - 1, finding.line + 2);
  return (
    <pre className="mt-3 rounded-lg bg-zinc-950 border border-zinc-800 text-xs overflow-auto py-2">
      {lines.map((line, i) => (
        <div key={i} className={`px-3 ${first + i === finding.line ? 'bg-orange-950/60 text-zinc-100' : 'text-zinc-400'}`}>
          <span className="inline-block w-10 select-none text-zinc-600">{first + i}</span>{line || ' '}
        </div>
      ))}
    </pre>
  );
}

export default function Review({ run, user, onOpen, onChange }) {
  const { review } = run;
  const [skipped, setSkipped] = useState([]);
  const { busy, error, run: act } = useAction();
  const chosen = review.findings.filter((f) => !skipped.includes(f.id)).map((f) => f.id);
  const toggle = (id) => setSkipped(skipped.includes(id) ? skipped.filter((s) => s !== id) : [...skipped, id]);
  const post = () => window.confirm(`Post ${chosen.length} ${chosen.length === 1 ? 'comment' : 'comments'} on ${run.reviewed.repo}#${run.reviewed.number} as you?`) && act(async () => {
    await postReview(run.request_id, chosen);
    onChange();
  });

  return (
    <div className="space-y-4">
      <p className="text-zinc-300">{review.summary}</p>
      {run.linked_ticket && <p className="text-sm text-zinc-500">Compared with ticket {run.linked_ticket.ticket_id}: {run.linked_ticket.title}</p>}
      {error && <Alert>{error}</Alert>}
      {review.findings.length === 0 && (
        <Card><p className="flex items-center gap-3 text-sm"><CheckCircle2 size={17} className="text-emerald-400 shrink-0" /> No problems found. See Checks for what was run.</p></Card>
      )}
      {review.findings.map((f) => (
        <Card key={f.id}>
          <label className="flex gap-3 cursor-pointer">
            <input type="checkbox" className="mt-1 accent-orange-600" checked={!skipped.includes(f.id)} onChange={() => toggle(f.id)} />
            <span className="min-w-0 flex-1">
              <span className="flex flex-wrap items-center gap-2 text-xs">
                <span className={`rounded-full border px-2 py-0.5 ${SEVERITY[f.severity][1]}`}>{SEVERITY[f.severity][0]}</span>
                <span className="text-zinc-500">{f.category.replace('_', ' ')}{f.evidence === 'reproduced' && ' · reproduced with a test'}</span>
              </span>
              <span className="block mt-1.5 font-medium text-zinc-100">{f.title}</span>
              <span className="block mt-0.5 font-mono text-xs text-zinc-500 break-all">{f.path}{f.line && `:${f.line}`}</span>
            </span>
          </label>
          <div className="pl-7 text-sm text-zinc-300 space-y-2 mt-3 whitespace-pre-wrap break-words">
            <p>{f.explanation}</p>
            <p><span className="text-zinc-500">When it goes wrong: </span>{f.failure}</p>
            {f.suggestion && <p><span className="text-zinc-500">Fix: </span>{f.suggestion}</p>}
            <Excerpt run={run} finding={f} />
          </div>
        </Card>
      ))}
      {review.findings.length > 0 && (
        <div className="flex flex-wrap items-center gap-3">
          <Button primary disabled={busy || !chosen.length} onClick={() => act(async () => onOpen((await fixFindings(run.request_id, chosen)).request_id))}>
            <Wrench size={15} /> Let the agent fix {chosen.length === review.findings.length ? 'these' : chosen.length}
          </Button>
          {user.can_create_pull_requests && !run.review_url && <Button disabled={busy || !chosen.length} onClick={post}><MessageSquare size={15} /> Post to GitHub</Button>}
          {run.review_url && <a className="link text-sm" href={run.review_url} target="_blank" rel="noreferrer">View the posted review</a>}
        </div>
      )}
      {review.dismissed.length > 0 && (
        <details className="text-sm text-zinc-400">
          <summary className="cursor-pointer">{review.dismissed.length} suspicion{review.dismissed.length === 1 ? '' : 's'} did not hold up</summary>
          <ul className="mt-2 space-y-2">
            {review.dismissed.map((d, i) => <li key={i} className="border-l border-zinc-700 pl-3"><span className="text-zinc-300">{d.title}</span><br />{d.reason}</li>)}
          </ul>
        </details>
      )}
    </div>
  );
}
