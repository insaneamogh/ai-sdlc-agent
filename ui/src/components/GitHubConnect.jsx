import React, { useState } from 'react';
import { ExternalLink } from 'lucide-react';
import { connectGitHub } from '../api';
import { Alert, Button, Field, useAction } from './ui';

const tokenUrl = (owner) => `https://github.com/settings/personal-access-tokens/new?${new URLSearchParams({
  name: 'AI SDLC Agent', description: 'Lets the agent read code and open pull requests', expires_in: '90',
  contents: 'write', pull_requests: 'write', issues: 'read', actions: 'read', ...(owner && { target_name: owner }),
})}`;
const CLASSIC = `https://github.com/settings/tokens/new?${new URLSearchParams({ description: 'AI SDLC Agent', scopes: 'repo' })}`;

/** Two steps: make a token on GitHub with everything filled in, and paste it. */
export default function GitHubConnect({ owner, onChange }) {
  const [token, setToken] = useState('');
  const { busy, error, run } = useAction();
  const submit = (event) => {
    event.preventDefault();
    event.stopPropagation(); // it may sit inside another form
    run(async () => { onChange(await connectGitHub(token)); setToken(''); });
  };
  return (
    <div className="space-y-4">
      <ol className="space-y-4 text-sm">
        <li className="flex gap-3">
          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-zinc-800 text-xs">1</span>
          <div className="min-w-0 space-y-2">
            <p className="text-zinc-300">Create a token on GitHub. The permissions are filled in: under <b className="font-medium text-zinc-100">Repository access</b>, choose the repositories the agent may open, then generate it.</p>
            <a href={tokenUrl(owner)} target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 rounded-lg bg-zinc-800 px-3 py-2 font-medium hover:bg-zinc-700">Create the token{owner && ` for ${owner}`} <ExternalLink size={14} /></a>
          </div>
        </li>
        <li className="flex gap-3">
          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-zinc-800 text-xs">2</span>
          <form onSubmit={submit} className="min-w-0 flex-1 space-y-3">
            <Field label="Paste it here">
              <div className="flex gap-2">
                <input className="input font-mono" type="password" autoComplete="off" required placeholder="github_pat_…" value={token} onChange={(e) => setToken(e.target.value)} />
                <Button primary type="submit" disabled={busy}>{busy ? 'Checking…' : 'Connect'}</Button>
              </div>
            </Field>
            {error && <Alert>{error}</Alert>}
          </form>
        </li>
      </ol>
      <p className="text-xs text-zinc-500">
        Stored encrypted on this server and never shown again. Is the repository in someone else’s personal account? GitHub only lets a <a className="link" href={CLASSIC} target="_blank" rel="noreferrer">classic token</a> open those.
      </p>
    </div>
  );
}
