# AI SDLC Agent

Understand the code an AI wrote before you accept it. Paste a link to a pull request, a commit or a repository, or paste
a diff or some code. You are walked through it one step at a time:

1. **The idea.** What is different now, and the way from a click through the server to the database, with the changed parts
   marked.
2. **What it does differently.** Both versions of every changed function are computed with the same inputs, and you see the
   input on which they disagree. See [Computed, not guessed](#computed-not-guessed).
3. **Each file, in the order the parts build on each other.** What it is for, what is different in words, the lines, who
   notices although it was not changed, and the ideas behind it (a port, a migration, `async`) where they are used.
4. **Before you accept it.** Bugs, risks and slop in the changed lines, things that were removed but are still used, and
   whether a test covers any of it.
5. **Did it stick?** A few questions. The answers are facts of the code.

All of this is worked out from the code before and after, without a model. Connect your own model and it also tells the
reasons, other ways it could have been done, and what the change leaves open, for a beginner or for an expert.

For a whole project there is a map of every file, what breaks when one changes, a review with exact lines, and documents to
keep: an audit, the coding standards measured from the code (and compared with the code from before AI assistants, when
there is any), and steps to run it on a server.

In a terminal, inside a project:

```bash
sdlc explain            # what is not committed yet
sdlc explain HEAD       # the last commit, or any other
```

## Computed, not guessed

An AI reviewer gives an opinion, and a second one gives another. This app first computes what can be computed, and asks a
model only about the rest.

```
$ sdlc check
Must be fixed (computed, not guessed):
- shop.py:2 With total = 0.0, when user is missing, `discount` gave 0.0. Now it stops with a missing value (None).
- use.py:3 calls `mean` with 1, but it takes 2: return mean([1.0])
```

How it works, without running any code of the project:

1. **One small language for many.** Functions of 15 languages are translated into one simple form (`app/proof/ir.py`).
2. **Side by side.** A small machine computes the old and the new version on hundreds of inputs made from the types and
   from the numbers and texts in the code (`machine.py`, `behaviour.py`). A database or a library it cannot see is an
   unknown that answers the same question the same way in both versions. The idea is from Microsoft's
   [SymDiff](https://www.microsoft.com/en-us/research/project/symdiff-differential-program-verifier/).
3. **All inputs at once.** For functions without open-ended loops, the solver Z3 proves that nothing changed for any input,
   or finds the one input in a million (`prove.py`). What it finds is computed again before anyone hears of it.
4. **Data flow.** Input from outside is followed through assignments, calls and files to queries, commands, paths and
   pages (`flow.py`).
5. **Callers** that no longer fit what a function takes (`check.py`).

What cannot be computed is said out loud: a lost `await`, a removed lock or decorator, another default, a changed `except`, the
size of numbers, imports and class settings. Such a change is listed as "read this yourself", never as "the same"
(`sight.py`). An independent reviewer set out to break this promise, and the 140 cases it collected are tests now.

Every finding says how sure it is: **proven** (nothing was assumed), **likely** (something was) or **opinion** (a style rule
or a model). Only a function that worked before and now fails, or a call that no longer fits, stops a change. Everything
else is a question to you, because no program can know what you wanted.

How good is it? The [scoreboard](https://ai-sdlc-agent-ai-sdlc.up.railway.app/#/scoreboard) has the numbers, including what it
misses. Measure it yourself with `python -m bench.run`.

### Follow one function, step by step

The tab **Trace**, and the same beside the map, shows a function at work on a real input: each line, every value, the calls into
other files, which error is raised where and who catches it, where its imports come from, who calls it, what runs before it on
the way from a click or a request (middleware), and what stays in memory at the end. For a change it shows both versions, and
the step at which they part. Inputs that reach every branch are found for you, or type your own. Nothing is executed.

### Two sign-ins, for two different things

Your account on the site keeps your work: an email address, or Claude, Google or GitHub if the owner has set them up. That says who
you are and nothing more. It does not let the site use your plan, and Anthropic does not allow that to sites like this one.

Your plan is used on your own computer. `sdlc web` and `sdlc connect` start the program you already have, Claude Code, Codex or
Antigravity, with the sign-in it already has. We never see a password or a token.

### Inside Claude Code, Codex, Cursor, Antigravity, Kiro and others

Keep the agent you like and the plan you pay for. In your project:

```bash
sdlc connect            # every agent that is installed; or name one: claude, codex, cursor, antigravity, kiro, grok, vscode, other
```

- **It checks while the agent works.** After an edit, the agent hears at once if the function it just touched now fails on an
  input that worked before. Before it says "done", all changed functions are computed. It gets the exact input, in the same
  conversation, while it still knows why it wrote the code. What it was told once and left on purpose is not repeated.
- **All agents share one memory.** What you asked, what was done, what is next and what was decided is kept in `.git/sdlc` on
  your computer and never committed. The agents you connect read it, and so do the companies behind them. When a plan runs out in the middle of a task, open the next agent and say
  "continue". See the notes with `sdlc notes`, delete them with `sdlc notes clear`.
- **It remembers why.** Rules, decisions and traps are kept as facts about a function (`remember`), and come back to any agent
  that works on that function. When its code has changed since, the fact says so. There is no database to run: an append-only
  log, searched by words. For names and numbers in code that [beats vectors and summaries](https://github.com/LF3551/agent-memory-benchmark), and it costs no tokens.
- **Your plan does the thinking.** Say "review my change with sdlc". The agent gets a brief with the changed functions and
  what was computed about them, thinks, and hands in findings. Those that do not point at a real line come back to it.

Connecting adds hooks, a tool server (`sdlc mcp`) and a short skill to the project, hidden from git, and leaves your own
settings alone. `sdlc disconnect` takes it out again. Tools the agent gets: `check_change`, `context`, `impact`,
`trace`, `resume_work`, `save_progress`, `remember`, `recall`, `review_brief` and `submit_review`. `sdlc connect other` prints
what to paste into any other app that speaks MCP.

In `sdlc web`, the page **My agents** does the same with buttons. There you can also let Claude Code, Codex or Antigravity
write the explanations, reviews and ticket runs of this app on your own plan, without an API key. The agent runs on your
computer as its maker ships it, with its own sign-in, and can only read. Public servers cannot do this, and do not try to.

Tried with the real programs: Claude Code, Codex and Antigravity. Cursor, Kiro, Grok Build and VS Code are written from their
documentation and tested only against the formats described there.

### In CI, and for your tests

```bash
sdlc check --base main --github                 # marks the lines in a pull request; exit code 1 when something is broken
sdlc check --tests "pytest -q"                  # breaks the changed lines on purpose and says which mistakes your tests miss
```

### What your model reads

A review by your own model gets the changed functions, the places that call them and the results above, not whole files.
Functions that were proven unchanged are left out. In between "too little" and "everything" it can look up other
functions itself, a few at a time. The page shows the size before you spend anything and what was used after.

### Several repositories, and other hosts

Paste up to five links to look at a system as one project. If one link is a pull request, you see what it breaks in the other
repositories: an address that is gone, or a field that a client still reads. Pull requests of GitHub and Azure DevOps and
merge requests of GitLab can be opened; connect private ones in **Settings**.

## It can write the code too

The same app has a coding agent for your terminal and your browser, on your own model key. When it is done, press
**Explain it to me**. Three ways to work with it:

- **A conversation.** Say what you want, in the terminal or the browser. The agent reads your code, edits it, runs the
  tests, and keeps going as you talk to it. Approve each step or let it work alone; undo any request.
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

![A coding session](docs/screenshots/05-session.jpg)
![Start a run](docs/screenshots/01-landing-page.png)
![A reviewed pull request](docs/screenshots/04-review.png)
![A verified run](docs/screenshots/02-verified-run.png)
![The trace of a run](docs/screenshots/03-trace.png)

## The robotics lab

Click the name of the app at the top left and it changes from software to robots. The same two kinds of reader: "I am learning"
for people who have never built anything, "I know my way" for engineers.

- **Run a real program.** Take an Arduino robot from GitHub, paste a sketch or upload your own. The app works out which pins are
  the left motor, the distance sensor or the floor sensors, and tells in plain words what one round of the loop does. Then the
  program, unchanged, drives a rover or an arm in 3D: edit it, stop at any line, press its buttons, send it Bluetooth commands,
  swap two motor wires. What the code does not say, such as whether a floor sensor reads high or low on black, is found by trying.
- **Program a robot.** A rover, a robot arm (SO-100), a drone (Crazyflie), a dog (Unitree Go1) and one that balances, in
  [MuJoCo](https://mujoco.org), the physics engine robotics research uses, inside the browser. 18 lessons, each checked by what
  the robot really does. Programs are written in a small part of Python that can use the robot and nothing else.
- **Find the fault.** Eight robots with something broken: a drifting gyro, a weak motor, a servo horn one tooth off. The
  numbers show which. Three more on the electronics bench.
- **Electronics bench.** Wire parts to an Arduino Uno or ESP32 and run Arduino C++. Voltages and currents are solved, so an LED
  without a resistor burns out.
- **How parts work.** 19 parts to take apart in 3D: motors, gears, joints, sensors, batteries, PID.
- **Design a robot.** Choose motor, battery, driver and wheels. Torque, current, grip and run time are calculated, then you
  drive the result.
- **Your own robot.** Open a URDF or MuJoCo model with its meshes. It stays in your browser.
- **Hardware code.** Firmware, robot models, ROS packages and KiCad files are read like any other project, with checks of their
  own: pins used twice or wrongly, variables shared with an interrupt, inertias that cannot exist, topics nobody sends, a
  `turnLeft()` that turns right, a robot that takes "no echo" for a wall.
- **Real devices.** A serial monitor and plotter over USB (Chrome and Edge), a live view of an SO-101 that can only read, and
  files that run a program from the simulator on an ESP32 rover, an SO-101 (LeRobot) or a Crazyflie (cflib). These files were
  tested against stand-ins, not on real robots.

How well does it do on code it has never seen? 123 sketches from about 90 small robot and Arduino projects on GitHub were split in two
halves by chance, and only one was looked at while building this. Of the 45 programs in the other half, 42 ran for 20 simulated
seconds without an error, 28 of them with nothing left out. Of about 17 robots among them, 10 were recognised at the first try,
and 14 after their ways of wiring were added.

Runs Arduino C++ with classes, pointers, macros and several files, and the libraries Servo, NewPing, AFMotor, LiquidCrystal,
SoftwareSerial, PID, QTRSensors, DHT, EEPROM and Button. Not simulated: templates, timer registers and interrupts of the chip, FreeRTOS tasks,
Wi-Fi and I2C devices such as an MPU6050. The page lists what it left out. A statement takes 16 µs on average, so very tight timing
differs from a real board. MicroPython is explained, but not run.

The robot models come from [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie), reduced for the web by
`ui/scripts/robots.mjs`. Their licences are beside them in `ui/public/robots`.

## Quick start

You need git, Python 3.11+ and Node 20.19+. Commands and tests run in a sandbox. macOS has one built in; on Linux, run
`apt install bubblewrap`. Anywhere else, use Docker: run `make sandbox` once after `make install`.

```bash
git clone https://github.com/insaneamogh/ai-sdlc-agent.git
cd ai-sdlc-agent
make install link
sdlc demo             # no key needed: the model's replies are scripted, the edits and tests are real
```

Then go to any project and type `sdlc explain`, or `sdlc` for the coding agent. The first start asks for a key from any provider, or uses Ollama.

For the browser, run `sdlc web` in the folder that holds your projects. It opens signed in. On a server, the first account becomes
the owner of the server, and takes over the keys and sessions of the terminal. Then:

1. Paste a key and choose a model.
2. In **Settings**, connect GitHub, and Jira or ClickUp if you use them. Your open tickets and the pull requests waiting
   for your review then appear on the start page.
3. Click one, or paste any link, and press start.

### Languages

Python, JavaScript, TypeScript, Vue, Svelte, HTML, Go, Rust, Java, Kotlin, Scala, C, C++, C#, Swift, Ruby, PHP, R, Lua and
shell are read with their functions, calls and imports. Web routes are found in FastAPI, Flask, Django, Express, NestJS,
Next.js, Gin, `net/http`, axum, actix, Spring, ASP.NET, Laravel, Rails and plumber. SQL, Docker, Compose, Kubernetes and
GitHub Actions files are read for what they set up.

### Private code

- **GitHub:** choose **Private repository** on the start page. It links to a GitHub token with the right permissions
  filled in; pick the repositories, paste the token, and they appear in the list. The agent clones with it and can open
  pull requests, and push later changes to the same one. The token is stored encrypted and never reaches the model.
- **GitLab and Azure DevOps:** connect them in **Settings** with a token that can read code.
- **Anything else** (Bitbucket, no Git at all): choose **Upload a folder** and drop the folder or a ZIP, up to 100 MB zipped.
  `.env` files, keys, `.git` and `node_modules` stay on your computer. Download the result, or a patch.
- **Keep it on your machine:** run `sdlc` in the folder.

Without a key, choose **Run the demo**. The demo's model answers are bundled and everything else
is real: the first version of the code has a bug, the generated tests catch it, and the repair step fixes it.

Other ways to run it:

```bash
make dev              # for working on this project: API with reload, UI on http://localhost:5000
make start            # one process: API and built UI on http://localhost:8001
docker compose up     # the same, in a container
```

On Windows, use WSL or Docker. A forgotten password is reset on the server with
`python -m app.accounts reset-password EMAIL`.

## Coding sessions

```
› Two tests fail in test_shop.py. Find out why and fix shop.py.

  Explored parse_price cheapest
  Edited shop.py +1 -1
    -    return max(prices)
    +    return min(prices)
  Ran pytest test_shop.py passed

● Done and checked  pytest test_shop.py passed on the final code
```

`sdlc` works directly in the current folder. Your commits and branches are never touched. In the browser, the owner can
open a local folder too, as a copy or directly; everyone can start from a repository or an empty project.

| | |
|---|---|
| Type while it works | Add a detail or change direction |
| `/plan`, `/build` | Plan without changing anything, then carry the plan out |
| `/undo`, `/diff` | Take back the last request's edits, or see everything that changed |
| `/permission ask`, `edits`, `auto` | Ask about every edit and command, about commands only, or about neither |
| `/model`, `/login` | Switch model in the middle of a session, or add a key |
| `/sessions`, `/resume`, `sdlc -c` | Carry on with earlier work |

For scripts and CI, this uses `ANTHROPIC_API_KEY` from the environment, asks nothing, and refuses whatever would need an
answer. The exit code is 0 when the result is checked, 2 when it is not verified and 1 when it failed. `--events` prints
every step as a line of JSON.

```bash
sdlc -p --json --provider anthropic --model claude-opus-5-6 "Fix the failing test"
```

What keeps it honest:

- **Done means checked.** The agent is sent back until a test or build has passed on exactly the final code. If it cannot
  show that, the result says **not verified** and why.
- **Tests are not the way out.** If it changed what an existing test expects, it is told to fix the code instead, and you
  are warned if the change stays.
- **Edits are checked at once** for new syntax and type errors, and the model sees the lines as they are afterwards.
- **Network is yours to give.** Commands have none unless you allow it for that command, for example to install packages.
- **Helpers.** Wide questions go to helper agents that read in their own context.
- **Smaller models get help:** a text format when they cannot call tools, rescue of tool calls written as prose, and edits
  that match despite wrong indentation.

## Tickets and reviews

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
| `sdlc`, `app/cli.py` | The terminal app |
| `app/coding` | Coding sessions: agent loop, tools, workspace and undo, sandbox, traces, session manager |
| `app/insight` | Explaining: before and after (`change.py`), the map, routes and data (`wiring.py`), review rules, documents |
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
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | | "Continue with GitHub". Make an [OAuth app](https://github.com/settings/developers) with the callback `https://YOUR-SITE/api/v1/auth/github/callback` |
| `CLAUDE_CLIENT_ID`, `CLAUDE_CLIENT_SECRET` | | "Continue with Claude". Make an [OAuth app](https://platform.claude.com/customers/oauth-apps) (Sign in with Claude for individuals, confidential client) with the callback `https://YOUR-SITE/api/v1/auth/with/claude/callback`. Ten test users can sign in at once; for everybody, Anthropic reviews the app and wants a domain of your own |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | | "Continue with Google", callback `https://YOUR-SITE/api/v1/auth/with/google/callback` |
| `ANTHROPIC_API_KEY` with `USE_ANTHROPIC_KEY=true` | | A Claude key for the owner's account. `ANTHROPIC_MODEL` chooses the model |
| `COOKIE_SECURE` | `false` | Set to `true` behind HTTPS |
| `APP_SECRET_KEY` | created in `DATA_DIR` | Encrypts stored keys. Losing or changing it means connecting again |
| `RUN_GENERATED_TESTS` | `auto` | `auto`: only in a sandbox. `true`: without one too, for the owner. `false`: never |
| `SANDBOX` | `auto` | `bubblewrap`, `seatbelt` (macOS) or `docker`; `auto` takes the first that works |
| `SANDBOX_NETWORK` | | Network for commands in sessions: `off`, `ask` or `on`. By default the owner is asked and others get none |
| `WORKSPACE_ALLOWED_ROOTS` | | Folders the owner may open from the browser. `sdlc web` sets it |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | | Sends traces of sessions to a collector: structure and token counts only |
| `INSTALL_DEPENDENCIES` | `true` | Install what a repository declares before running its tests |
| `MAX_RUN_TOKENS` | `5000000` | Stops a run that uses more |
| `OPENAI_*`, `GITHUB_TOKEN`, `JIRA_*`, `CLICKUP_TOKEN` | | Credentials for the owner, instead of the Settings page |

## Security

- **Keys** are encrypted at rest, sent only to their provider, and never returned by the API or written to a trace.
  Whoever can read both the database and the secret key on the server can decrypt them.
- **The first account is the owner.** Create it before others can reach the server. Only the owner can use the
  credentials in `.env`, run tests without a sandbox, open folders of this machine, give commands network access, or connect
  servers on a private network. Whoever has a shell on the machine is the owner in the terminal.
- **Commands of a session** can write only to the project, and cannot read the rest of your home folder, change the
  project's `.git` or see the app's environment. `.env` files and private keys are never shown to the model.
- **Tests are untrusted code.** In the sandbox they have no network and cannot see the app's files. With
  `RUN_GENERATED_TESTS=true` and no sandbox they have the app's user, files and network, so use that only with
  repositories and tickets you trust. When the app itself runs in Docker it has no sandbox, so this applies there too.
- **Installing dependencies runs no package code**: only Python wheels, npm packages without install scripts, and Go
  modules, from their public registries. The code runs later, with the tests, in the sandbox.
- **On the public internet**, put HTTPS in front, set `COOKIE_SECURE=true`, and block outgoing traffic to your internal
  network: custom server addresses are checked before each use, but DNS answers can change right after.
- Pull requests are opened only when a person clicks the button, always as drafts, on a new branch. Reviews are posted the
  same way, and never approve or block.
- **Connector tools run without asking you** in ticket runs, and in sessions set to `auto`. Agents read tickets and code that others wrote, which can try to misuse them.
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
| `POST /api/v1/insights` | Explain something: `source: {type: auto, text}` with a link, a diff or code |
| `GET /api/v1/insights/{id}`, `/result` | How far it is, and everything the pages show |
| `GET /api/v1/insights/{id}/file`, `/symbol`, `/impact`, `/context` | One file, one function, what depends on it, and the code that fits a question |
| `GET /api/v1/insights/{id}/documents/{name}.md` | `change`, `overview`, `audit`, `standards` or `runbook` |
| `POST /api/v1/insights/{id}/story`, `/explain`, `/review` | What your own model adds |
| `POST /api/v1/sessions/uploads` | Send a project as a ZIP (the raw request body), for `source: {type: upload, id}` |
| `POST /api/v1/sessions` | Start a coding session: `task`, `source`, `mode`, `permission` |
| `GET /api/v1/sessions/{id}/code.zip` | The whole project as the agent left it |
| `GET /api/v1/sessions/{id}/events` | Follow it live (server-sent events), resumable with `after` |
| `POST /api/v1/sessions/{id}/messages`, `/undo`, `/cancel` | Steer it, take back its latest edits, stop it |
| `GET /api/v1/sessions/{id}/diff`, `/trace`, `/graph` | Results |
| `POST /api/v1/sessions/{id}/pull-request` | Push a branch and open a draft pull request |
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

- Explanations come from reading the code, never from running it. Calls that are put together while the program runs are
  missed, and connections that are only likely say so. No finding means no known mistake was found, not that there is none.
- Dependencies are read from the root of the repository. Private registries, git dependencies and Python packages without
  a wheel are not installed; the verdict is then *unverified* and says why.
- Tests run with pytest, `node:test`, Jest, Vitest or `go test`, without a network, database or browser. Other languages get the code graph and syntax checks, but
  their runs end *unverified*.
- Links between symbols come from names and imports, not from a compiler. Uncertain ones are marked as likely.
- Repositories over 2 GB are not cloned, those over 100 MB compressed are refused for tickets, and reviews of more than 400 changed files.
- MCP servers that only allow a browser sign-in (OAuth), or that run as a local program, cannot be connected.
- One server process. Runs are not shared between several. Terminals can work next to it; the browser shows their sessions
  live, but only the terminal can stop them.

## License

MIT
