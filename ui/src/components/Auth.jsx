import React, { useEffect, useState } from 'react';
import { Github, Layers } from 'lucide-react';
import { authOptions, logIn, signUp } from '../api';
import { Alert, Button, Card, Field, useAction } from './ui';

export default function Auth({ onDone, problem }) {
  const [options, setOptions] = useState(null);
  const [isNew, setIsNew] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const { busy, error, setError, run } = useAction();
  useEffect(() => { if (problem) setError(problem); }, [problem, setError]);

  useEffect(() => {
    authOptions()
      .then((found) => {
        setOptions(found);
        setIsNew(found.first_account);
      })
      .catch((e) => setError(e.message));
  }, [setError]);

  const submit = (event) => {
    event.preventDefault();
    run(async () => onDone(await (isNew ? signUp : logIn)({ email, password }), isNew));
  };

  return (
    <main className="min-h-screen flex items-center justify-center p-4">
      <div className="w-full max-w-sm space-y-6">
        <div className="text-center">
          <span className="inline-block bg-gradient-to-br from-orange-500 to-orange-700 rounded-xl p-3 mb-4"><Layers size={26} /></span>
          <h1 className="text-2xl font-bold">{isNew ? 'Create your account' : 'Welcome back'}</h1>
          <p className="mt-2 text-sm text-zinc-400">
            {options?.first_account
              ? 'This is the first account, so it becomes the owner of this server.'
              : 'Understand code changes, find what they break, and keep all your coding agents on the same page.'}
          </p>
        </div>
        <Card>
          {options?.github && (
            <>
              <a href="/api/v1/auth/github" className="mb-4 flex w-full items-center justify-center gap-2 rounded-lg border border-zinc-700 px-4 py-2.5 text-sm font-medium hover:bg-zinc-800"><Github size={17} aria-hidden />Continue with GitHub</a>
              <p className="mb-4 text-center text-xs text-zinc-500">or with an email address</p>
            </>)}
          <form onSubmit={submit} className="space-y-4">
            {error && <Alert>{error}</Alert>}
            <Field label="Email">
              <input className="input" type="email" autoComplete="email" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} />
            </Field>
            <Field label="Password" hint={isNew ? '(at least 10 characters)' : ''}>
              <input className="input" type="password" required minLength={isNew ? 10 : undefined} autoComplete={isNew ? 'new-password' : 'current-password'}
                value={password} onChange={(e) => setPassword(e.target.value)} />
            </Field>
            <Button primary type="submit" disabled={busy} className="w-full">
              {busy ? 'One moment…' : isNew ? 'Create account' : 'Sign in'}
            </Button>
          </form>
        </Card>
        {options?.signup && !options.first_account && (
          <p className="text-center text-sm text-zinc-400">
            {isNew ? 'Already have an account?' : 'New here?'}{' '}
            <button type="button" className="link" onClick={() => { setIsNew(!isNew); setError(null); }}>
              {isNew ? 'Sign in' : 'Create an account'}
            </button>
          </p>
        )}
      </div>
    </main>
  );
}
