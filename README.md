# AI SDLC Agent

Describe a change, get back tested code. You bring the model: paste a key from any provider, or point it at a model on your own machine.

The agent clones your repository into an isolated workspace, reads it through a code graph and language servers, edits files, runs the tests in a sandbox, and shows you a diff you can turn into a pull request. Every model call, tool call and check is recorded in a trace.

![A finished task](docs/screenshots/01-finished-task.png)

## Quick start

Needs Python 3.11+, Node 18+ and git.

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
```
```bash
cd ui && npm install && npm run build
```
```bash
.venv/bin/uvicorn app.main:app --port 8001
```

Open http://localhost:8001/app/, create an account and paste a model key. For interface development, run `npm run dev` in `ui/` and open http://localhost:5000.

## Bring your own model

| Works with | How |
|---|---|
| Anthropic | Official SDK, with prompt caching and reasoning kept across steps |
| OpenAI | Chat Completions, switching to Responses for models that need it |
| Gemini, OpenRouter, Groq, Mistral, DeepSeek, xAI, Together, Fireworks | Their OpenAI-compatible APIs |
| Ollama | Its own API, so the context window is set properly |
| Anything else | Any OpenAI-compatible URL: vLLM, LM Studio, LiteLLM, a company gateway |

A key is checked against its provider before it is saved, encrypted at rest, never returned by the API and removed from traces. The model list comes from the provider. Models without tool calling are given a text format for it.

## How the harness works

1. **Prepare.** Copy or clone the repository, then index it.
2. **Understand.** `explore_code` returns the source of the relevant symbols, the call paths between them and what depends on them, in one call. `code_intel` asks a language server for definitions, references and types.
3. **Change.** Edits must match text the model has really read. Each one is checked straight away for new syntax and type errors.
4. **Check.** "Done" is only accepted when a test or build has passed on exactly the final code. Otherwise the agent is sent back, and if it still cannot show a passing check the result says **not verified** and why.
5. **Ship.** Review the diff, ask for follow-ups, download a patch or open a pull request.

Long conversations are condensed into notes, repeated steps are caught, and every task has step and token limits. You can stop or redirect a task while it runs.

### Code graph

Tree-sitter parses Python, JavaScript, TypeScript, Go, Rust, Java, C#, Ruby, PHP, C, C++, Kotlin and Swift into symbols and references, stored in SQLite per workspace and updated after every edit. Matches made by scope or import are told apart from matches made by name alone.

**SpannerCG (optional).** If your organisation runs [SpannerCG](https://github.com/cloudspannerecosystem/spannercg), `explore_code` can query that shared graph instead. Install its CLI, run `spannercg setup` and `spannercg index`, then set `SPANNERCG_ENABLED=true` and list the repositories in `SPANNERCG_REPOS`. Files the agent has edited always come from the local graph, and the local graph takes over if SpannerCG cannot be reached.

### Language servers

Python works out of the box (basedpyright). TypeScript, Go, Rust and C/C++ are used when `typescript-language-server`, `gopls`, `rust-analyzer` or `clangd` is on the server's `PATH`. Settings shows which were found.

### Sandbox

Commands get no network, no server environment variables, and write access to the workspace only. `SANDBOX_MODE=auto` uses Docker, then bubblewrap, then macOS `sandbox-exec`. If none is available, commands are turned off rather than run unprotected.

## Traces

The Trace tab shows each request as a timeline of model calls, tool calls and checks with timings, tokens, cache use, and the exact input and output. Download it as JSON, or set `OTEL_EXPORTER_OTLP_ENDPOINT` to send spans to a collector (structure and token counts only).

![Trace](docs/screenshots/02-trace.png)

## Configuration

Every setting is in [.env.example](.env.example). For a shared or public server:

- Set `APP_ENV=production` and `APP_SECRET_KEY`, and serve it over HTTPS.
- Run **one** server process. Running tasks and live updates are held in memory; a restart ends running tasks, which can be continued.
- Leave `ALLOW_SERVER_CREDENTIALS` off, or every user can spend your keys.
- Set `SIGNUP_ENABLED=false` once everyone has an account.

## API

Interactive docs are at `/docs`. All routes are under `/api/v1` and use the session cookie from signing in.

| Route | Purpose |
|---|---|
| `POST /auth/signup`, `/auth/login`, `/auth/logout` | Accounts |
| `GET/POST /keys`, `GET /keys/{id}/models` | Model, GitHub and Jira credentials |
| `POST /runs` | Start a task: `task` or `ticket_id`, `source`, `mode`, `permission` |
| `GET /runs/{id}/events` | Live events (SSE), resumable with `after` |
| `POST /runs/{id}/messages` | Redirect a running task, or follow up on a finished one |
| `GET /runs/{id}/diff`, `/trace`, `/graph` | Results |
| `POST /runs/{id}/pull-request` | Push a branch and open a pull request |
| `POST /analyze`, `/analyze/stream` | The original ticket pipeline: requirements, code and tests as text |

## Project layout

```
app/api          routes: accounts and keys, runs, ticket pipeline
app/llm          provider catalog and one client for all of them
app/harness      agent loop, tools, workspace, sandbox, traces, run manager
app/codegraph    tree-sitter extraction, graph store, SpannerCG adapter
app/lsp          language server client
app/orchestration, app/agents   the ticket pipeline
ui/src           React interface
tests            run against a scripted model, so no keys or network are needed
```

## Tests

```bash
.venv/bin/python -m pytest
```

## License

MIT License
