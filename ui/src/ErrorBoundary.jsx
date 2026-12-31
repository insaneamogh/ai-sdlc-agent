import React from 'react';

const GONE = /dynamically imported module|Importing a module script|preload CSS/i; // the page is older than the files on the server

export default class ErrorBoundary extends React.Component {
  state = { error: null };

  static getDerivedStateFromError(error) { return { error }; }

  componentDidCatch(error, info) { console.error('ErrorBoundary caught', error, info.componentStack); }

  /** A broken page must not take the other ones with it. */
  componentDidUpdate(before) { if (this.state.error && before.place !== this.props.place) this.setState({ error: null }); }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    const old = GONE.test(String(error));
    return (
      <div role="alert" className="mx-auto max-w-lg p-6 pt-24">
        <h1 className="text-xl font-semibold">{old ? 'There is a newer version' : 'This page has a problem'}</h1>
        <p className="mt-2 text-sm leading-relaxed text-soft">{old ? 'The app was updated while this page was open, or the connection was lost. Load it again to go on.' : 'Your work on the server is safe. Load the page again, or go to another one.'}</p>
        {!old && <p className="mt-3 break-words rounded-lg bg-sunk p-3 font-mono text-xs text-soft">{String(error)}</p>}
        <button type="button" onClick={() => window.location.reload()} className="mt-5 rounded-lg bg-brand px-4 py-2 text-sm font-medium text-on-brand hover:opacity-90">Load again</button>
      </div>);
  }
}
