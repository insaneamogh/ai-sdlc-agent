import React, { useState } from 'react';
import { Check, MessageSquare, RefreshCw } from 'lucide-react';
import { addressFeedback, approveRun, getFeedback, replyToRun } from '../api';
import { Alert, Button, Card, useAction } from './ui';

function MessageForm({ label, placeholder, busy, onSend, children }) {
  const [text, setText] = useState('');
  const submit = (event) => {
    event.preventDefault();
    onSend(text.trim(), () => setText(''));
  };
  return (
    <form onSubmit={submit} className="space-y-3">
      <textarea className="input" rows={3} aria-label={label} placeholder={placeholder} value={text} onChange={(e) => setText(e.target.value)} />
      <div className="flex flex-wrap gap-2">
        {children}
        <Button type="submit" disabled={busy || !text.trim()}><MessageSquare size={15} /> {label}</Button>
      </div>
    </form>
  );
}

/** Shown while a run waits for its requirements to be approved. */
export function Approval({ run, onChange }) {
  const { busy, error, run: act } = useAction();
  const go = (action) => act(async () => {
    await action();
    onChange();
  });
  return (
    <Card title="Are these requirements right?" className="border-orange-900/70">
      <p className="-mt-2 mb-4 text-sm text-zinc-400">No code is written until you approve them. Or say what should change.</p>
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      <MessageForm label="Ask for changes" placeholder="For example: a discount can never exceed 50%" busy={busy}
        onSend={(text) => go(() => replyToRun(run.request_id, text))}>
        <Button primary disabled={busy} onClick={() => go(() => approveRun(run.request_id))}><Check size={15} /> Approve and write code</Button>
      </MessageForm>
    </Card>
  );
}

/** What was said about the result, and a box to say more. */
export function Conversation({ run, onChange }) {
  const { busy, error, run: act } = useAction();
  const open = run.status === 'completed' && run.provider !== 'demo' && run.action !== 'review_pull_request';
  if (!open && !run.conversation.length) return null;
  return (
    <Card title="Conversation">
      {run.conversation.length > 0 && (
        <ul className="space-y-3 mb-4">
          {run.conversation.map((message, i) => (
            <li key={i} className={`rounded-xl px-3.5 py-2.5 text-sm ${message.role === 'user' ? 'bg-zinc-800 text-zinc-100' : 'border border-zinc-800 text-zinc-300'}`}>
              <span className="block text-xs text-zinc-500 mb-1">{message.role === 'user' ? 'You' : 'Agent'}</span>
              <p className="whitespace-pre-wrap break-words max-h-60 overflow-auto">{message.text}</p>
            </li>
          ))}
        </ul>
      )}
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      {open && (
        <MessageForm label="Send" placeholder="Ask for a change, or ask why something was done" busy={busy}
          onSend={(text) => act(async () => {
            await replyToRun(run.request_id, text);
            onChange();
          })} />
      )}
    </Card>
  );
}

/** Review comments and failed checks on the run's pull request. */
export function PullRequest({ run, onChange }) {
  const [feedback, setFeedback] = useState(null);
  const [skipped, setSkipped] = useState([]);
  const { busy, error, run: act } = useAction();
  const chosen = feedback?.items.filter((item) => !skipped.includes(item.id)) || [];
  const toggle = (id) => setSkipped(skipped.includes(id) ? skipped.filter((s) => s !== id) : [...skipped, id]);

  const notes = feedback && [
    feedback.state !== 'open' && `This pull request is ${feedback.state}.`,
    !feedback.items.length && 'No new review comments or failed checks.',
    feedback.pending_checks > 0 && `${feedback.pending_checks} check${feedback.pending_checks === 1 ? ' is' : 's are'} still running.`,
    !feedback.checks_read && 'Your GitHub token cannot read checks.',
    feedback.ignored > 0 && `${feedback.ignored} from people without write access left out.`,
  ].filter(Boolean).join(' ');

  return (
    <Card title="Pull request" aside={
      <Button disabled={busy} onClick={() => act(async () => setFeedback(await getFeedback(run.request_id)))}>
        <RefreshCw size={14} /> Check for feedback
      </Button>
    }>
      {error && <Alert>{error}</Alert>}
      {!feedback && !error && <p className="text-sm text-zinc-500">Reads review comments and failed checks. Nothing is pushed until you say so.</p>}
      {notes && <p className="text-sm text-zinc-400">{notes}</p>}
      {feedback?.items.length > 0 && (
        <>
          <ul className="mt-3 space-y-2">
            {feedback.items.map((item) => (
              <li key={item.id}>
                <label className="flex gap-3 rounded-xl border border-zinc-800 p-3 cursor-pointer">
                  <input type="checkbox" className="mt-1 accent-orange-600" checked={!skipped.includes(item.id)} onChange={() => toggle(item.id)} />
                  <span className="min-w-0 flex-1 text-sm">
                    <span className="block text-xs text-zinc-500 break-all">{item.author}{item.path && ` · ${item.path}${item.line ? `:${item.line}` : ''}`}</span>
                    <span className="block whitespace-pre-wrap break-words max-h-40 overflow-auto text-zinc-300">{item.text}</span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
          <Button primary className="mt-3" disabled={busy || !chosen.length || run.status !== 'completed'} onClick={() => act(async () => {
            await addressFeedback(run.request_id, chosen.map((item) => item.id));
            setFeedback(null);
            onChange();
          })}>Let the agent address {chosen.length === feedback.items.length ? 'these' : chosen.length}</Button>
        </>
      )}
    </Card>
  );
}
