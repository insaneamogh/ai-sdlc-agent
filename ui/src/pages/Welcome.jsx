import React, { useState } from 'react';
import { Layers } from 'lucide-react';
import api from '../api';
import ConnectModel from '../components/ConnectModel';
import { DemoButton } from './NewTask';
import { Button, ErrorNote, Field, Input } from '../ui';

const Frame = ({ title, text, step, children }) => (
  <main className="flex min-h-full items-center justify-center p-4">
    <div className="w-full max-w-lg">
      <div className="mb-6 flex items-center gap-2.5">
        <span className="rounded-lg bg-brand p-2 text-on-brand"><Layers size={18} aria-hidden /></span>
        <span className="font-semibold">AI SDLC Agent</span>
      </div>
      <div className="panel p-6 sm:p-8">
        {step && <p className="mb-1 text-xs text-faint">{step}</p>}
        <h1 className="text-xl font-semibold">{title}</h1>
        <p className="mb-6 mt-1 text-sm text-soft">{text}</p>
        {children}
      </div>
    </div>
  </main>
);

export function SignIn({ onDone }) {
  const [creating, setCreating] = useState(true);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      onDone(await (creating ? api.signup : api.login)(email, password));
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };
  return (
    <Frame step={creating ? 'Step 1 of 2' : ''} title={creating ? 'Create your account' : 'Sign in'}
      text={creating ? 'A coding agent that edits your code, runs the tests and shows the diff. You bring the model, with your own key.' : 'Welcome back.'}>
      <form onSubmit={submit} className="space-y-4">
        <Field label="Email"><Input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <Field label="Password" hint={creating ? 'At least 10 characters' : ''}>
          <Input type="password" autoComplete={creating ? 'new-password' : 'current-password'} required minLength={creating ? 10 : 1} value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>
        <ErrorNote>{error}</ErrorNote>
        <Button kind="primary" type="submit" busy={busy} className="w-full">{creating ? 'Create account' : 'Sign in'}</Button>
      </form>
      <p className="mt-5 text-center text-sm text-soft">
        {creating ? 'Already have an account?' : 'New here?'}{' '}
        <button type="button" className="text-brand-ink underline" onClick={() => { setCreating(!creating); setError(''); }}>{creating ? 'Sign in' : 'Create an account'}</button>
      </p>
    </Frame>
  );
}

export function FirstModel({ onDone, onSkip }) {
  return (
    <Frame step="Step 2 of 2" title="Connect a model" text="Use a key from any provider, or a model running on your own machine.">
      <ConnectModel onDone={onDone} />
      <p className="mt-5 flex items-center justify-between border-t border-line pt-4 text-sm"><span onClick={onSkip}><DemoButton /></span><button type="button" className="text-soft underline hover:text-ink" onClick={onSkip}>Skip for now</button></p>
    </Frame>
  );
}
