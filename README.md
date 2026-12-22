# AI SDLC Agent

Give it a ticket. It works out the requirements, writes the code and the tests, checks the result, repairs what
fails, and hands you a diff to review or a draft pull request.

A run ends with a verdict you can rely on:

| Verdict | Meaning |
|---|---|
| **verified** | The files parse, every functional requirement has a test, and the tests ran and passed |
| **unverified** | Something could not be checked. The run says what and why |
| **failed** | A check failed and the repair attempts did not fix it. It cannot be published |

![Start a run](docs/screenshots/01-landing-page.png)
![A verified run](docs/screenshots/02-verified-run.png)

## Quick start

You need Python 3.11+ and Node 20.19+.

```bash
git clone https://github.com/insaneamogh/ai-sdlc-agent.git
cd ai-sdlc-agent
make install
make dev
```

Open http://localhost:5000 and choose **Run the demo**. It needs no API key: the model's answers for one sample
ticket are bundled, and everything else is real. The first version of the code has a bug, the generated tests catch
it, and the repair step fixes it.

To work on your own tickets, copy `.env.example` to `.env`, set `OPENAI_API_KEY` and restart. Any server with an
OpenAI-compatible API works; set `OPENAI_BASE_URL` and `OPENAI_MODEL`, for example for Ollama or vLLM.

Other ways to run it:

```bash
make start            # one process: API and built UI on http://localhost:8001
docker compose up     # the same, in a container
```

On Windows, use WSL or Docker.

## How it works

```mermaid
graph TD
    START([Ticket]) --> CTX[Load ticket and repository]
    CTX --> REQ[Analyze requirements]
    REQ --> CODE[Generate code]
    CODE --> TEST[Generate tests]
    TEST --> VERIFY{Verify}
    VERIFY -->|failed, attempts left| REPAIR[Repair]
    REPAIR --> VERIFY
    VERIFY --> REVIEW([Review, patch or draft PR])
```

- **Tickets** come from Jira (Cloud or Data Center), a GitHub issue (`owner/repo#12`), a pull request, or are typed in.
  A ticket that cannot be found is an error; nothing is made up.
- **Repository context.** The repository is downloaded once at a fixed commit. Files are ranked against the ticket
  with BM25 and packed into a budget, which shrinks when the model cannot hold it.
- **Changes** to existing files are search/replace edits that must match exactly once. Diffs are computed from the
  result, so the patch always applies to that commit.
- **Model replies** are validated against a schema. A bad reply goes back to the model with the reason, up to 3 times.
- **Verification** checks syntax (Python, JSON, JavaScript), requirement coverage, and runs pytest or `node:test`.
- **Run history** is in SQLite: every step, event and model call with its tokens and time. A failed or interrupted
  run resumes at the step it stopped at.

| Folder | Contents |
|---|---|
| `app/agents` | Prompts and the four model-backed steps |
| `app/orchestration` | LangGraph workflow, background runner, run store |
| `app/services` | GitHub, Jira, repository context, applying changes, verification |
| `app/llm` | Model client and demo provider |
| `app/api` | HTTP API |
| `ui` | React UI |

## Configuration

All settings are environment variables or lines in `.env`. `.env.example` lists the rest.

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | | Model access. Without it or a base URL, the app is in demo mode |
| `OPENAI_BASE_URL` | OpenAI | Another OpenAI-compatible server |
| `OPENAI_MODEL` | `gpt-4o` | Default model; can be changed per run |
| `GITHUB_TOKEN` | | Private repositories, higher rate limit, pull requests |
| `JIRA_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN` | | Jira tickets |
| `RUN_GENERATED_TESTS` | `false` | Run generated tests. Needed for a **verified** verdict with a real model |
| `ENABLE_PR_CREATION` | `false` | Show the button that opens a draft pull request |

## Security

- **`RUN_GENERATED_TESTS=true` executes code a model wrote, and code from the target repository.** It runs with a
  timeout and without the app's environment variables, but it is not a sandbox: it has the app's user, files and
  network. Turn it on only for repositories and tickets you trust, preferably in the container.
- **The API has no login.** Anyone who can reach it can use your model key and read what your GitHub token can read.
  Keep it on localhost or put an authenticating proxy in front.
- Pull requests are opened only when a person clicks the button, always as drafts, on a new branch.
- Files that look like secrets (`.env`, private keys) are never sent to the model.

## API

Interactive docs are at http://localhost:8001/docs.

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/runs` | Start a run and return at once |
| `GET /api/v1/runs`, `GET /api/v1/runs/{id}` | Recent runs, one run |
| `GET /api/v1/runs/{id}/events` | Follow a run (server-sent events, works with `EventSource`) |
| `GET /api/v1/runs/{id}/patch` | The change, for `git apply` |
| `POST /api/v1/runs/{id}/pull-request` | Open a draft pull request |
| `POST /api/v1/workflow/resume` | Resume a failed or interrupted run |
| `POST /api/v1/analyze` | Start a run and wait for the result |
| `POST /api/v1/analyze/stream` | Start a run and stream its events |

```bash
curl -s localhost:8001/api/v1/analyze -H 'Content-Type: application/json' \
  -d '{"ticket_id": "PROJ-125", "action": "full_pipeline"}'
```

`action` is `full_pipeline`, `analyze_requirements`, `generate_code` or `generate_tests`.

## Development

```bash
make test
```

The tests use no network or credentials. They run the pipeline against local stand-ins for the model and GitHub APIs.

## Limits

- Tests run with the packages installed next to the app. If the target repository needs others, the verdict is
  *unverified* and names the missing package.
- Repositories over 100 MB compressed are refused.
- One server process. Runs are not shared between several.

## License

MIT
