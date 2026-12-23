# AI SDLC Agent

A coding agent harness for any model. Paste one link and press start:

- **A ticket** from Jira, ClickUp or GitHub, or a task in your own words. The agent explores your repository, writes the
  code and the tests, runs them, repairs what fails, and hands you a diff or a draft pull request.
- **A pull request.** The agent runs the checks, looks for what will go wrong, tries to refute its own findings, and
  shows what is left. Then you let it fix them, or post them on GitHub.

Everyone signs up and brings their own key: Anthropic, OpenAI, Google Gemini, OpenRouter, xAI, DeepSeek, Mistral,
Groq, Together AI, or any OpenAI-compatible server such as Ollama or vLLM.

A change ends with a verdict you can rely on:

| Verdict | Meaning |
|---|---|
| **verified** | The files parse, every functional requirement has a test, the new tests pass, and no existing test broke |
| **unverified** | Something could not be checked. The run says what and why |
| **failed** | A check failed and the repair attempts did not fix it. It cannot be published |

![Start a run](docs/screenshots/01-landing-page.png)
![A reviewed pull request](docs/screenshots/04-review.png)
![A verified run](docs/screenshots/02-verified-run.png)
![The trace of a run](docs/screenshots/03-trace.png)

## Quick start

You need Python 3.11+ and Node 20.19+. Tests run in a sandbox, so also set up one of these:

- **macOS, or any system with Docker:** run `make sandbox` once, after `make install`. It builds the image tests run in.
- **Linux:** `apt install bubblewrap`.

```bash
git clone https://github.com/insaneamogh/ai-sdlc-agent.git
cd ai-sdlc-agent
make install
make dev
```

Open http://localhost:5000 and create an account. The first account becomes the owner of the server. Then:

1. Paste a key and choose a model.
2. In **Settings**, connect GitHub, and Jira or ClickUp if you use them. Your open tickets and the pull requests waiting
   for your review then appear on the start page.
3. Click one, or paste any link, and press start.

Without a key, choose **Run the demo**. The demo's model answers are bundled and everything else
is real: the first version of the code has a bug, the generated tests catch it, and the repair step fixes it.

Other ways to run it:

```bash
make start            # one process: API and built UI on http://localhost:8001
docker compose up     # the same, in a container
```

On Windows, use WSL or Docker. A forgotten password is reset on the server with
`python -m app.accounts reset-password EMAIL`.

## How it works

```mermaid
graph TD
    START([Ticket]) --> CTX[Load repository, build code graph]
    CTX --> REQ[Analyze requirements]
    REQ --> CODE[Write code]
    CODE --> TEST[Write tests]
    TEST --> VERIFY{Verify}
    VERIFY -->|failed, attempts left| REPAIR[Repair]
    REPAIR --> VERIFY
    VERIFY --> REVIEW([Review, patch or draft PR])
    REVIEW -->|you reply, or a reviewer does| REVISE[Revise]
    REVISE --> VERIFY
```

Each model-backed step is an agent loop. The model starts with an outline of the repository and the best matches for
the ticket, then calls tools on a private copy until it is done:

| Tools | Purpose |
|---|---|
| `explore`, `impact` | Source of the relevant symbols with their callers and callees; everything a change may affect |
| `search`, `read_file`, `list_files` | For what is not a symbol |
| `replace_symbol`, `edit_file`, `write_file`, `delete_file` | Precise edits. `replace_symbol` swaps one function or class and leaves every other byte alone |
| `check_code` | Syntax, then new type and name errors from a language server |
| `run_tests` | The tests that reach the change, in the sandbox |

- **Code graph.** Tree-sitter parses Python, JavaScript, TypeScript, Go, Java, Rust, C, C++, C#, Ruby and PHP into
  symbols linked by calls, inheritance and imports. One `explore` call replaces many searches and file reads. Files are
  parsed once per content, so a new commit only costs what changed. The idea follows Google's
  [SpannerCG](https://github.com/cloudspannerecosystem/spannercg), but this graph is local and needs no database. If you
  run SpannerCG, set `SPANNERCG_COMMAND` and agents can also query your organization's shared graph.
- **Language server.** Python is checked with basedpyright. `typescript-language-server`, `gopls` and `rust-analyzer`
  are used when they are installed and the sandbox is available. Only errors the change introduced are reported.
- **Models.** Claude uses Anthropic's own API with adaptive reasoning and prompt caching; the others use chat
  completions. Options a model rejects are dropped, and a model without tool support gets whole files instead.
- **Verification** is separate from the agent, so it cannot talk its way past it. Existing tests are run before and
  after the change, and only new failures count. The repair step may not edit existing tests.
- **Your say.** Tick a box to approve or correct the requirements before any code is written. Reply to a finished run to
  ask for a change or a reason; the result is verified again.
- **Pull requests.** After opening a draft, **Check for feedback** collects failed checks and review comments from people
  with write access. The agent works on the ones you pick, and you push the result with another click.
- **Reviews.** The pull request is compared with the commit it started from. Syntax, credentials in added lines, new type
  errors, its own tests, and tests that passed before run first. One agent then follows the change through the code
  graph, and can write throwaway tests to prove a suspicion; a second pass tries to refute every finding. The linked
  ticket, failed CI logs and existing comments are taken into account. Fixes are based on the pull request's branch.
- **Connectors.** Add [MCP](https://modelcontextprotocol.io) servers in Settings to give agents more tools: Context7 for
  library documentation, DeepWiki, GitHub, Linear, or any server that speaks Streamable HTTP and accepts a key.
- **Dependencies.** Packages the repository declares are installed before its tests run, and reused by later runs.
- **Tracing.** Every model turn and tool call is stored with its input, output, tokens, cache use and time. Watch it
  live or open the timeline later.
- **Tickets** come from Jira (Cloud or Data Center), ClickUp or GitHub issues, with their acceptance criteria, checklists
  and latest comments. The repository comes from a link in the ticket, or is the one you used for that project before.
- **House rules.** Agents read `AGENTS.md`, `CLAUDE.md` and `CONTRIBUTING.md` when the repository has them.
- **Runs** are durable. Closing the browser does not stop them, and a stopped, failed or interrupted run resumes at the
  step it had reached.

| Folder | Contents |
|---|---|
| `app/agents` | Prompts, the model-backed steps, and the tools |
| `app/codegraph` | Parsing, the symbol graph, the language server client |
| `app/llm` | Provider catalog, both wire formats, the agent loop, the MCP client, the demo |
| `app/orchestration` | LangGraph workflow, background runner, run and trace store |
| `app/services` | GitHub, Jira, ClickUp, workspace, sandbox, verification, pull request checks |
| `app/accounts.py`, `app/api` | Accounts and encrypted credentials, HTTP API |
| `ui` | React UI |

## Configuration

People connect their own model, GitHub, Jira, ClickUp and MCP servers in **Settings**. The server itself needs no configuration;
`.env.example` lists every option. The ones that matter most:

| Variable | Default | Purpose |
|---|---|---|
| `ALLOW_SIGNUP` | `true` | `false` closes sign-up after the first account |
| `COOKIE_SECURE` | `false` | Set to `true` behind HTTPS |
| `APP_SECRET_KEY` | created in `DATA_DIR` | Encrypts stored keys. Losing or changing it means connecting again |
| `RUN_GENERATED_TESTS` | `auto` | `auto`: only in a sandbox. `true`: without one too, for the owner. `false`: never |
| `SANDBOX` | `auto` | `bubblewrap` or `docker`; `auto` prefers bubblewrap |
| `INSTALL_DEPENDENCIES` | `true` | Install what a repository declares before running its tests |
| `MAX_RUN_TOKENS` | `5000000` | Stops a run that uses more |
| `OPENAI_*`, `GITHUB_TOKEN`, `JIRA_*`, `CLICKUP_TOKEN` | | Credentials for the owner, instead of the Settings page |

## Security

- **Keys** are encrypted at rest, sent only to their provider, and never returned by the API or written to a trace.
  Whoever can read both the database and the secret key on the server can decrypt them.
- **The first account is the owner.** Create it before others can reach the server. Only the owner can use the
  credentials in `.env`, run tests without a sandbox, or connect servers on a private network.
- **Tests are untrusted code.** In the sandbox they have no network and cannot see the app's files. With
  `RUN_GENERATED_TESTS=true` and no sandbox they have the app's user, files and network, so use that only with
  repositories and tickets you trust. When the app itself runs in Docker it has no sandbox, so this applies there too.
- **Installing dependencies runs no package code**: only Python wheels, npm packages without install scripts, and Go
  modules, from their public registries. The code runs later, with the tests, in the sandbox.
- **On the public internet**, put HTTPS in front, set `COOKIE_SECURE=true`, and block outgoing traffic to your internal
  network: custom server addresses are checked before each use, but DNS answers can change right after.
- Pull requests are opened only when a person clicks the button, always as drafts, on a new branch. Reviews are posted the
  same way, and never approve or block.
- **Connector tools run without asking you.** Agents read tickets and code that others wrote, which can try to misuse them.
  Tools the server marks as read-only are preselected; add others only if you would let a stranger trigger them. Code
  excerpts can end up in the questions an agent asks a connector.
- Files that look like secrets (`.env`, private keys) are never sent to the model. Common kinds of keys inside other files
  are replaced by a placeholder in prompts and traces; passwords and unusual keys are not recognized.

## API

Interactive docs are at http://localhost:8001/docs. Requests need the session cookie from `/auth/login`.

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/auth/signup`, `/auth/login`, `/auth/logout` | Accounts |
| `POST /api/v1/providers/{id}/models`, `PUT /api/v1/providers/{id}` | Check a key, connect a model |
| `POST /api/v1/runs` | Start a run and return at once |
| `POST /api/v1/resolve` | What a link, id or text refers to |
| `GET /api/v1/work` | Your open tickets and pull requests |
| `POST /api/v1/runs/{id}/fix`, `/post-review` | Fix chosen problems of a review, or post them |
| `GET /api/v1/runs`, `GET /api/v1/runs/{id}` | Recent runs, one run |
| `GET /api/v1/runs/{id}/events` | Follow a run (server-sent events, works with `EventSource`) |
| `GET /api/v1/runs/{id}/trace`, `/trace/{span}` | Model and tool calls, and one of them in full |
| `GET /api/v1/runs/{id}/patch` | The change, for `git apply` |
| `POST /api/v1/runs/{id}/cancel` | Stop a run |
| `POST /api/v1/runs/{id}/approve` | Approve the requirements, for runs started with `review_requirements` |
| `POST /api/v1/runs/{id}/reply` | Ask for a change, or ask a question |
| `POST /api/v1/runs/{id}/pull-request` | Open a draft pull request, or push later changes to it |
| `GET /api/v1/runs/{id}/pull-request/feedback` | New review comments and failed checks |
| `POST /api/v1/runs/{id}/pull-request/address` | Let the agent work on chosen feedback |
| `POST /api/v1/workflow/resume` | Resume a stopped, failed or interrupted run |
| `POST /api/v1/analyze` | Start a run and wait for the result |

```bash
curl -s -c cookies.txt localhost:8001/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email": "you@example.com", "password": "your password"}'
curl -s -b cookies.txt localhost:8001/api/v1/analyze -H 'Content-Type: application/json' \
  -d '{"input": "https://github.com/owner/repo/pull/42"}'
```

`input` takes any link, id or text. `action` is `full_pipeline`, `analyze_requirements`, `generate_code`, `generate_tests` or
`review_pull_request`; by default a pull request is reviewed and anything else runs the full pipeline.

## Development

```bash
make test
```

The tests use no network or credentials. They run the pipeline against local stand-ins for the
OpenAI, Anthropic, GitHub, ClickUp and MCP servers.

## Limits

- Dependencies are read from the root of the repository. Private registries, git dependencies and Python packages without
  a wheel are not installed; the verdict is then *unverified* and says why.
- Tests run with pytest, `node:test`, Jest, Vitest or `go test`, without a network, database or browser. Other languages get the code graph and syntax checks, but
  their runs end *unverified*.
- Links between symbols come from names and imports, not from a compiler. Uncertain ones are marked as likely.
- Repositories over 100 MB compressed are refused, and reviews of more than 400 changed files.
- MCP servers that only allow a browser sign-in (OAuth), or that run as a local program, cannot be connected.
- One server process. Runs are not shared between several.

## License

MIT
