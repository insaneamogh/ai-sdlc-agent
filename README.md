# AI SDLC Agent

A coding agent for your terminal and your browser that runs on **your own model key**, from any provider or a model on your machine.

Say what you want. It reads the code, edits files, runs the tests in a sandbox, and only calls the work done when a check has passed on the final code.

![Approving an edit in the browser](docs/screenshots/01-approve-an-edit.jpg)

## Quick start

Needs macOS or Linux (WSL on Windows), Python 3.11+, Node 20.19+ and git.

```bash
git clone https://github.com/insaneamogh/ai-sdlc-agent.git && cd ai-sdlc-agent && make install link
```

Watch it fix two bugs in a sample project. No key needed: the model's replies are scripted, the edits and tests are real.

```bash
sdlc demo
```

Then use it on your own code:

```bash
cd your-project && sdlc
```

The first start asks for a model key. Paste one from any provider, or choose Ollama.

## In the terminal

`sdlc` works directly in the current folder. Your commits and branches are never touched.

```
› Two tests fail in test_shop.py. Find out why and fix shop.py.

  Explored parse_price cheapest
  Edited shop.py +1 -1
    -    return max(prices)
    +    return min(prices)
  Ran pytest test_shop.py passed

● Done and checked  pytest test_shop.py passed on the final code
```

| | |
|---|---|
| Type while it works | Add a detail or change direction |
| `/plan`, `/build` | Plan without changing anything, then carry the plan out |
| `/undo`, `/diff` | Take back the last request's edits, or see everything that changed |
| `/permission ask`, `edits`, `auto` | Ask about every edit and command, about commands only, or about neither |
| `/model`, `/login` | Switch model in the middle of a session, or add a key |
| `/sessions`, `/resume`, `sdlc -c` | Carry on with earlier work |
| `@` | Complete a file name |

For scripts and CI:

```bash
sdlc -p --json --provider anthropic --model claude-opus-5-6 "Fix the failing test"
```

This uses `ANTHROPIC_API_KEY` from the environment, asks nothing, and refuses anything that would need an answer. The exit code is 0 when the result is checked, 2 when it is not verified and 1 when it failed. `--events` prints every step as a line of JSON.

## In the browser

```bash
sdlc web
```

People sign up, add their own key and give the agent a GitHub repository, a local folder or an empty project. It can start from a GitHub issue or a Jira ticket. Repositories are worked on as a copy, and the result is a diff, a patch or a draft pull request. Local folders can be copied or edited directly.

## Bring your own model

| Works with | How |
|---|---|
| Anthropic | Official SDK, with prompt caching and reasoning kept across steps |
| OpenAI | Chat Completions, switching to Responses for models that need it |
| Gemini, OpenRouter, Groq, Mistral, DeepSeek, xAI, Together, Fireworks | Their OpenAI-compatible APIs |
| Ollama | Its own API, so the context window is set properly |
| Anything else | Any OpenAI-compatible URL: vLLM, LM Studio, LiteLLM, a company gateway |

A key is checked with its provider before it is saved, encrypted at rest, never returned by the API and removed from traces.

Smaller models get help: a text format when they have no tool calling, rescue of tool calls they write as prose, edits matched despite wrong indentation, and errors that say what to do next.

## How the harness works

1. **Understand.** `explore_code` returns the source of the relevant symbols, the call paths between them and what depends on them, in one call. `code_intel` asks a language server for definitions, references and types. Wide questions go to helper agents that read in their own context. `AGENTS.md`, `CLAUDE.md` and `CONTRIBUTING.md` are followed.
2. **Change.** Edits must match text the model has really read. Each one is checked at once for new syntax and type errors, and the model sees the lines as they are afterwards.
3. **Check.** "Done" is only accepted when a test or build has passed on exactly the final code. Otherwise the agent is sent back, and if it still cannot show a passing check the result says **not verified** and why. If it changed what an existing test expects, it is sent back to fix the code instead, and you are warned if the change stays.
4. **Undo or ship.** Every request can be taken back, except in files you have edited since.

Long conversations are condensed into notes, repeated steps are caught, and every task has step and token limits.

### Sandbox

Commands can write only to the project, cannot read the rest of your home folder or change the project's `.git`, and see none of the agent's environment. They have no network unless you approve it for that command, for example to install packages. `.env` files and private keys are never shown to the model.

`SANDBOX_MODE=auto` uses Docker, then bubblewrap, then macOS `sandbox-exec`. If none works, commands are turned off rather than run unprotected.

### Code graph

Tree-sitter parses Python, JavaScript, TypeScript, Go, Rust, Java, C#, Ruby, PHP, C, C++, Kotlin and Swift into symbols and references, stored in SQLite and updated after every edit.

**SpannerCG (optional).** If your organisation runs [SpannerCG](https://github.com/cloudspannerecosystem/spannercg), `explore_code` can query that shared graph instead. Install its CLI, run `spannercg setup` and `spannercg index`, then set `SPANNERCG_ENABLED=true` and list the repositories in `SPANNERCG_REPOS`. Files the agent has edited always come from the local graph, which also takes over if SpannerCG cannot be reached.

### Language servers

Python works out of the box (basedpyright). TypeScript, Go, Rust and C/C++ are used when `typescript-language-server`, `gopls`, `rust-analyzer` or `clangd` is on the `PATH`.

### Traces

Every model call, tool call and check is recorded with its timing, tokens, cache use, input and output. See them in the Trace tab or with `/trace`, or set `OTEL_EXPORTER_OTLP_ENDPOINT` to send spans to a collector (structure and token counts only).

![Trace](docs/screenshots/02-trace.png)

## Running it for a team

Every setting is in [.env.example](.env.example).

- Set `APP_ENV=production` and `APP_SECRET_KEY`, and serve it over HTTPS.
- Run **one** server process. Running tasks and live updates are held in memory; a restart ends running tasks, which can be continued.
- Leave `ALLOW_SERVER_CREDENTIALS` off, or every user can spend your keys.
- Leave `WORKSPACE_ALLOWED_ROOTS` empty, or every user can open those folders.
- Set `SIGNUP_ENABLED=false` once everyone has an account.

`docker compose up` runs the same server in a container. Commands inside it need bubblewrap to be allowed to create namespaces, which many hosts block. Settings shows whether the sandbox works; without it, commands are off and results cannot be verified.

## API

Interactive docs are at `/docs`. Routes are under `/api/v1` and use the session cookie from signing in.

| Route | Purpose |
|---|---|
| `POST /auth/signup`, `/auth/login`, `/auth/logout` | Accounts |
| `GET/POST /keys`, `GET /keys/{id}/models` | Model, GitHub and Jira credentials |
| `POST /runs` | Start a task: `task` or `ticket_id`, `source`, `mode`, `permission` |
| `GET /runs/{id}/events` | Live events (SSE), resumable with `after` |
| `POST /runs/{id}/messages` | Redirect a running task, follow up on a finished one, or build a plan |
| `PATCH /runs/{id}` | Change its permission level or model |
| `POST /runs/{id}/undo` | Take back the latest request's edits |
| `GET /runs/{id}/diff`, `/trace`, `/graph` | Results |
| `POST /runs/{id}/pull-request` | Push a branch and open a draft pull request |

## Project layout

```
sdlc, app/cli.py terminal app
app/api          web API: accounts and keys, runs
app/harness      agent loop, tools, workspace, sandbox, traces, run manager
app/llm          provider catalog, one client for all of them, the scripted demo
app/codegraph    tree-sitter extraction, graph store, SpannerCG adapter
app/lsp          language server client
app/services     Jira and GitHub
ui/src           React interface
```

## Development

```bash
make dev
```
```bash
make test
```

The tests run against a scripted model, so they need no keys and no network.

## License

MIT
