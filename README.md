[English](README.md) | [简体中文](README.zh-CN.md)

# The Machine (TM)

[![PyPI](https://img.shields.io/pypi/v/the-machine.svg)](https://pypi.org/project/the-machine/)
[![Python versions](https://img.shields.io/pypi/pyversions/the-machine.svg)](https://pypi.org/project/the-machine/)
[![CI](https://github.com/beyondalbert/tm/actions/workflows/ci.yml/badge.svg)](https://github.com/beyondalbert/tm/actions/workflows/ci.yml)

A local AI agent that can control your machine, extensible and policy-controlled.

TM is a Python agent harness inspired by the architecture of [pi](../pi), rebuilt
around a configurable allow/deny/ask policy for filesystem, shell, and network
access.

## Status

Core agent, providers, built-in tools, permissions, and CLI are working. See
the phase table below.

## Installation

`the-machine` is on [PyPI](https://pypi.org/project/the-machine/). [uv](https://docs.astral.sh/uv/)
is recommended (it can also install Python for you).

Install uv (once):

```powershell
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

On Windows keep the installer in a child process as shown: `irm ... | iex` on its
own runs it inside your current shell, so the script's internal `exit 1` closes
the window before the error is readable.

### Install the `tm` command (recommended)

```bash
uv tool install "the-machine[all]"
uv tool update-shell   # add the tool bin dir to PATH; restart the terminal afterwards
tm --help
```

Or with pip, inside a virtual environment:

```bash
pip install "the-machine[all]"
```

`[all]` pulls in the Anthropic, Google, and TUI extras. Drop it for a minimal
install (OpenAI-compatible providers only; `--tui` then needs `textual`).

### From source

```bash
uv tool install "the-machine[all] @ git+https://github.com/beyondalbert/tm"
# without git:
uv tool install "the-machine[all] @ https://github.com/beyondalbert/tm/archive/refs/heads/main.tar.gz"
```

### From a clone (development)

```bash
git clone https://github.com/beyondalbert/tm
cd tm
uv sync --all-extras
uv run tm --help
```

### First run

```bash
tm --login deepseek        # store an API key (input visible)
tm "list the files in this folder"
```

Requires Python 3.8+. uv installs a suitable interpreter automatically. The
Google provider needs Python 3.9+ and the TUI needs 3.8.1+.

For a copy-paste setup (key, model, recommended `settings.toml`), see
**[docs/quickstart.md](docs/quickstart.md)**.

### Updating

```bash
tm --update
```

`tm --update` checks PyPI and upgrades in place. It uses whichever installer owns
the environment (uv tool, pipx, or pip), so uv is not required. On Windows the
running `tm.exe` cannot replace itself, so the upgrade runs in a small detached
helper (log: `<config>/update.log`); exit tm and start it again when it finishes.

## Providers

Multi-provider via official SDK adapters. Domestic providers first (DeepSeek,
Qwen, Kimi, Zhipu GLM), then OpenAI and any OpenAI-compatible endpoint
(Ollama, vLLM, LM Studio).

Set the API key for the provider you want, then run:

```powershell
$env:DEEPSEEK_API_KEY = "sk-..."
python -m uv run tm "list the files in this folder"
```

### Where to set the API key

Three options, in order of convenience:

1. **Store it once (recommended)**. Prompts for the key (visible, so you can
   confirm it) and saves it to the credentials file:

   ```powershell
   python -m uv run tm --login deepseek
   ```

   After saving, TM echoes back a masked preview (for example
   `sk-000...0000 (35 chars)`) so you can confirm it was entered correctly.

   Saved to `<config>/credentials.toml`:
   - Windows: `%APPDATA%\the-machine\credentials.toml`
   - Linux/macOS: `~/.config/the-machine/credentials.toml`

   The file looks like:

   ```toml
   [providers]
   deepseek = "sk-..."
   qwen = "sk-..."
   ```

2. **Environment variable** (session or persistent):

   ```powershell
   # current shell only
   $env:DEEPSEEK_API_KEY = "sk-..."
   # persistent for your user (restart the terminal afterwards)
   [Environment]::SetEnvironmentVariable("DEEPSEEK_API_KEY", "sk-...", "User")
   ```

3. **Override the config location** with `TM_CONFIG_DIR` if you do not want the
   default directory.

Stored credentials take precedence over environment variables.

Providers and env vars:

| Provider | Id | Env var | Default model |
|---|---|---|---|
| DeepSeek | `deepseek` | `DEEPSEEK_API_KEY` | deepseek-v4-pro |
| Qwen (DashScope) | `qwen` | `DASHSCOPE_API_KEY` | qwen-plus |
| Moonshot (Kimi) | `moonshot` | `MOONSHOT_API_KEY` | moonshot-v1-32k |
| Zhipu (GLM) | `zhipu` | `ZHIPUAI_API_KEY` | glm-4-plus |
| SiliconFlow | `siliconflow` | `SILICONFLOW_API_KEY` | DeepSeek-V3 |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` | claude-3-5-sonnet-latest |
| Google Gemini | `google` | `GEMINI_API_KEY` | gemini-2.0-flash |
| OpenAI | `openai` | `OPENAI_API_KEY` | gpt-4o |
| Groq | `groq` | `GROQ_API_KEY` | llama-3.3-70b-versatile |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` | claude-3.5-sonnet |
| Together AI | `together` | `TOGETHER_API_KEY` | Llama-3.3-70B |
| xAI | `xai` | `XAI_API_KEY` | grok-2-latest |
| Ollama (local) | `ollama` | – | qwen2.5:7b |

Anthropic and Google use their official SDKs; the rest use the OpenAI-compatible
adapter. `ollama` and other local servers need no key.

List models: `tm --list-models`.

### Custom providers and models

Define your own provider (any OpenAI-compatible, Anthropic, or Google endpoint)
or extra models in `<config>/models.toml` (Windows:
`%APPDATA%\the-machine\models.toml`). It is merged over the built-in catalog, so
`tm --list-models` and `/model` pick it up without editing code.

The interactive helper writes these files for you:

```bash
tm models add                 # add a custom OpenAI-compatible model (local or hosted)
tm models edit local          # change provider fields (base URL, key env, default model)
tm models edit-model local my-model --reasoning  # change one model's metadata
tm models delete local        # remove a provider (and clear it as the default if set)
tm models list                # show providers and per-model metadata
tm models sync deepseek       # fetch the provider's /models list and replace stale entries
tm models sync deepseek --append  # add new models but keep entries the server omitted
```

`tm models edit-model <provider> <model>` edits one existing model entry and
leaves the provider default and `settings.toml` untouched unless `--default` is
given. `--reasoning` / `--no-reasoning` sets the model's `reasoning` flag;
omitting it keeps the current value. `--context-window`, `--max-tokens`, and
`--rename` update the other model fields. `tm models list` prints each model's
`reasoning`, `context`, and `max_tokens` values plus a `[default]` marker.

`sync` mirrors the server list by writing `models_mode = "replace"`, so models
removed upstream disappear from `tm --list-models`. Existing context-window,
token-limit, cost, and custom fields are kept for model ids that still exist.
When the provider's `/models` response exposes reasoning capability metadata
(such as OpenRouter `supported_parameters`, Google `thinking`, or a generic
`reasoning` / `supports_reasoning` field), `sync` updates the model's
`reasoning` flag too. If the server does not report it, existing values are kept
and new models default to `false`; set it manually with
`tm models edit-model <provider> <model> --reasoning`.

```toml
[providers.myprovider]
name = "My Provider"
api = "openai-completions"          # or anthropic-messages / google-generative-ai
base_url = "https://api.example.com/v1"
api_key_env = "MYPROVIDER_API_KEY"  # a name, or a list of names
default_model = "my-model"

[[providers.myprovider.models]]
id = "my-model"
context_window = 32768
max_tokens = 4096
input_cost = 0.5        # optional: USD per 1M tokens
output_cost = 1.5
cache_read_cost = 0.05

# add or override models on a built-in provider
[[providers.deepseek.models]]
id = "deepseek-v4-lite"
context_window = 65536
```

To ignore the built-in model list and use only the entries above, add
`models_mode = "replace"` to the provider table (and update `default_model` if
needed). The same marker is written by `tm models sync`.

Store the key with `tm --login myprovider`, or set the env var named above.
Switch to a custom model with `/model my-model` or `tm --model my-model`.

## Modes

| Command | Behavior |
|---|---|
| `tm` | Interactive TUI (Textual) with tools and permissions |
| `tm "prompt"` | One-shot agent run |
| `tm --no-tui` | Plain console REPL instead of the TUI |
| `tm --tui` | Force the TUI (default when interactive) |
| `tm --tui-inline` | Draw the TUI inline (no alternate screen); try this if SSH/Xshell mangles the screen |
| `tm --terminal-info` | Print terminal type, encoding, size, and session diagnostics |
| `tm --read-only` | Only read/grep/find/ls tools |
| `tm --no-python` | Disable the python tool (shell stays) |
| `tm --dry-run` | Show what would change without mutating the machine |
| `tm --no-tools` | Plain chat, no machine control |
| `tm --yolo` | Auto-approve every action |
| `tm -p` | One-shot, reads stdin when no prompt is given |
| `tm --json` | Emit agent events as JSON lines (for integration) |
| `tm -c` | Continue the most recent session here (the default) |
| `tm --new-session` | Start a fresh session instead of continuing the latest |
| `tm -r` | Pick a saved session to resume (`--all-sessions` to include other dirs) |
| `tm --no-extensions` | Skip loading `.aiagent/extensions` |
| `tm --no-auto-compact` | Disable automatic context compaction |
| `tm --max-turns N` | Max agent turns per prompt (default 300) |
| `tm --max-retries N` | Retries for transient network errors (default 3) |
| `tm --lang en\|zh\|auto` | UI language (default: settings) |
| `tm --telemetry` | Write redacted spans to `<config>/telemetry.jsonl` |
| `tm --durable` | Persist a durable restart point per run to `<config>/state.jsonl` |
| `tm --no-mouse` | Let the terminal handle mouse selection/copy |
| `tm --approve` | Trust project-local files for this run (`-a`) |
| `tm --no-approve` | Ignore project-local files for this run (`-na`) |
| `tm serve --stdio` | Serve TM over JSON-RPC so another tool can drive it |
| `tm mcp-serve` | Expose TM as an MCP server (`tm_run` tool) |
| `tm acp` | Serve TM over the Agent Client Protocol (editor subset) |

Context files (`AGENTS.md` / `CLAUDE.md`, walking up from cwd, plus the global
config dir) are appended to the system prompt. Disable with `--no-context-files`.

When stdout is not a terminal (piped or redirected), `TERM` is `dumb`, the
terminal is too small, or `textual` is not installed, `tm` falls back to the
console REPL automatically. The Windows console does not use `TERM`, so the TUI
starts normally there even when it is unset.

**Terminal compatibility (SSH / Xshell / SecureCRT).** The TUI forces UTF-8
output, because a server locale such as `zh_CN.GBK` would otherwise crash the
renderer on box-drawing and CJK glyphs. It also steps `TERM=xterm` up to 256
colors automatically: Rich/Textual would otherwise use 16 colors, which can make
text and backgrounds collapse on Xshell. Override the color system with
`TM_TUI_COLOR_SYSTEM=16|256|truecolor` (or set `TEXTUAL_COLOR_SYSTEM`), and use
`tm --terminal-info` to see the detected `TERM`, encoding, size, color system,
and session type. Two reliable fallbacks: `tm --tui-inline` draws the TUI inline
without the alternate screen (also `TM_TUI_INLINE=1`), and `tm --no-tui` uses the
plain console REPL. Running tm inside `tmux` is another workaround for terminals
that mishandle full-screen redraws.

**Copying text.** The TUI captures the mouse for in-app selection and scrolling.
Drag to select text and press `Ctrl+Shift+C` to copy it. Copying uses the real
system clipboard (`clip`/`Set-Clipboard` on Windows, `pbcopy`, `wl-copy`, or
`xclip`/`xsel`), with an OSC52 fallback for terminals that support it. With no
selection, `Ctrl+Shift+C` copies the last reply. You can also run `/copy [n]` to
copy the nth-from-last reply. If copying does nothing (some terminals intercept
`Ctrl+Shift+C`), start the TUI with `--no-mouse` and use the terminal's own
selection (Shift+drag on most terminals). Set `mouse = false` in settings to make
that the default.

## Embedding (`tm serve`)

Another tool (editor, desktop app, CI script, another agent) can drive TM over
a process boundary instead of a terminal:

```bash
tm serve --stdio --mode policy --max-sessions 4
```

- Transport: JSON-RPC 2.0, one JSON object per line, over stdin/stdout. stdout
  carries the protocol only; diagnostics go to stderr.
- Methods: `initialize`, `prompt`, `cancel`, `steer`, `followUp`, `approve`,
  `session/info`, `session/create`, `session/open`, `session/list`,
  `session/fork`, `session/set-model`, `session/compact`, `session/undo`,
  `session/close`, `session/delete`, `providers/list`, `models/list`,
  `shutdown` (plus `credentials/set|clear` with `--allow-host-credentials`).
- Notifications: `event` (every `AgentEvent`), `turn/end` (status, final text,
  stop reason, usage, `changedFiles` with diffs), and `permission/request` /
  `permission/expired` when the approval bridge is enabled.

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}
{"jsonrpc":"2.0","id":2,"method":"session/create","params":{"cwd":"./pkg","access":"read-only"}}
{"jsonrpc":"2.0","id":3,"method":"prompt","params":{"content":"fix the failing test"}}
{"jsonrpc":"2.0","method":"turn/end","params":{"sessionId":"...","turnId":"...","status":"done",
 "text":"...","changedFiles":[{"path":"pkg/a.py","added":2,"removed":1,"diff":"..."}]}}
```

Each session has its own cwd, tool allowlist, and access mode (`normal`,
`read-only`, `dry-run`); `session/undo` reverts its file changes through the
same journal `/undo` uses. Approval behavior is chosen at startup and never
widened by the host:

| `--mode` | Actions the policy leaves as `ask` |
|---|---|
| `policy` (default) | denied; no notification |
| `host` | bridged to the host as `permission/request`, timeout denies |
| `yolo` | allowed, still audited as a host decision |

A host selects the model (`session/create {"model": ...}`, `session/set-model`).
API keys normally come from the environment when the host spawns TM, from a
host-owned `TM_CONFIG_DIR` prepared with `tm --login`, or from the user's own
configuration. A host that learns the key after launch (IDE settings dialog,
per-tenant vault, rotation) can start with `--allow-host-credentials` and call
`credentials/set` / `credentials/clear`; that path is memory-only unless
`persist: true`, returns a masked preview instead of the key, and rebinds open
sessions immediately. `providers/list` exposes only booleans, and
`tm serve` starts with `session: null` plus a warning when no usable model is
configured, so a host can offer a provider-setup flow instead of failing.

Embedders can restrict a run (`--read-only`, `--no-python`, `--no-tools`,
`--dry-run`) but cannot widen it: the policy in `src/tm/permissions/` stays
authoritative, and `audit.jsonl` records `host decision` for approvals the host
gave.

### MCP and ACP

```bash
tm mcp-serve --mode policy     # MCP host gets one tm_run tool
tm acp                         # editor-native agent (ACP subset)
```

`tm mcp-serve` exposes `tm_run {prompt, cwd?, idempotencyKey?}` to MCP hosts; it
cannot approve anything, so only policy-allowed actions run. `tm acp` covers
`initialize`, `session/new`, `session/prompt`, `session/cancel`,
`session/update` streaming, and `session/request_permission`.

### Python SDK

```python
from tm.sdk import TmClient

async with TmClient.connect(cwd=".") as client:
    client.on_permission(lambda request: "allow")
    session = await client.create_session(access="read-only")
    result = await (await session.prompt("explain src/tm/tools")).wait()
    print(result.status, result.text, [c.path for c in result.changed_files])
```

Embedding TM inside another product (white-label: users never configure TM) is
covered in **[docs/embedding-guide.md](docs/embedding-guide.md#8-white-label-embedding-the-end-user-never-sees-tm)**:
`--config-dir` per tenant, host-chosen model, host-supplied key, product
instructions, retention, and error mapping.

Start with **[docs/embedding-guide.md](docs/embedding-guide.md)** for the
integration walkthrough (JSON-RPC loop, SDK, MCP, ACP, credentials, reconnect
recipe, checklist). The protocol reference, security model, and the list of what
is deliberately not implemented live in
**[docs/design/embedding.md](docs/design/embedding.md)**.

## Permissions

Every file, shell, and network action is evaluated against a policy. Deny rules
win, then allow rules, then the default decision. **All actions are allowed by
default** (`default = "allow"`, `default_read = "allow"`), so access does not
need approval unless a rule says otherwise. Set `default = "ask"` or add `ask`
rules to require approval; `a` (always) remembers the scope and persists it to
`<config>/approvals.json`, so it survives a restart. All decisions are appended
to `<config>/audit.jsonl`.

To reduce prompts during a session, `/auto on` (or `Ctrl+Y` in the TUI) auto
approves everything that is not explicitly denied for the rest of the session;
`/auto off` returns to prompting, and `tm --yolo` starts in that mode. A built-in
list of destructive commands always asks and is never remembered, as does
`elevate`.

Policy files are merged from `<config>/policy.toml` (global) and
`<cwd>/.aiagent/policy.toml` (project). Example:

```toml
default = "allow"        # writes, shell, network (set "ask" to require approval)
default_read = "allow"   # reads (set "ask" to require approval)

[files.read]
allow = ["**"]
deny = ["**/.env", "**/id_rsa"]

[files.write]
allow = ["src/**", "tests/**"]
deny = [".git/**"]

[shell]
allow = ["git *", "ls *", "pytest *"]
deny = ["rm -rf *", "shutdown*", "format *"]

[network]
allow = ["api.deepseek.com"]
```

File rules are **folder-aware**: a rule naming a directory (`src`, `src/`, or
`src/**`) covers everything under it, so you can control access per folder
instead of per file. When the policy leaves an action as `ask` and you answer
`a` (always), TM remembers the **scope**: the containing folder for file actions,
the **program** for shell commands (`git` covers `git status`, `git log`, ...),
and the host for network actions.

Note: shell commands are matched textually. TM cannot reliably stop a shell
command from making network calls; use a sandbox/container when you need a hard
network boundary.

**Project trust.** Project-local resources that can run code or change the policy
(`.aiagent/extensions`, `.aiagent/skills`, `.aiagent/prompts`, `.agents/skills`,
`.aiagent/policy.toml`, `.aiagent/SYSTEM.md`) are loaded only after you trust the
directory. TM asks on first use, remembers the decision in `<config>/trust.json`,
and honors `--approve`/`--no-approve`, `/trust [off]`, and the
`default_project_trust` setting (`ask` | `always` | `never`). Context files such
as `AGENTS.md` are not gated. Non-interactive runs (`-p`, `--json`, `tm serve`, `tm mcp-serve`)
do not prompt, so any action the policy leaves as `ask` is declined; add `deny`
rules to scope what they may do.

**Changes and undo.** Mutating tools append to `<config>/changes/changes.jsonl`.
File writes/edits snapshot the previous content; package installs and service
start/stops record enough to reverse them, so `/undo [n]` restores the previous
state. Destructive shell commands (a built-in deny list) always need an explicit,
non-remembered approval. `elevate` is never auto-approved or remembered. Use
`tm --dry-run` to preview mutations without applying them.

## Interactive commands

Inside `tm` (agent REPL or TUI) type `/` for commands:

| Command | Description |
|---|---|
| `/help` | list commands |
| `/model [pattern]` | list models or switch model |
| `/new` | start a new session |
| `/session` | show current session id/path |
| `/resume [n\|id]` | resume a saved session (`/resume` opens a picker) |
| `/tree [n]` | list conversation points, or branch from point n |
| `/fork [n]` | fork the session (at point n) into a new file |
| `/compact [note]` | summarize older context |
| `/recover` | reconcile interrupted durable operations |
| `/undo [n]` | roll back the last n reversible changes |
| `/copy [n]` | copy the nth-from-last reply to the clipboard |
| `/lang [en\|zh\|auto]` | set the UI language |
| `/thinking [level]` | set the thinking level (auto/off/low/medium/high) |
| `/settings` | edit settings.toml interactively |
| `/skills` | list available skills |
| `/skill:<name>` | load a skill into the conversation |
| `/prompts` | list prompt templates |
| `/<template> [args]` | expand a prompt template |
| `/exit` | quit |

`/settings` opens a modal editor in the TUI (a numbered prompt in the plain
console): pick a field, toggle a boolean with Enter, or type a number/string.
Saving merges only the changed keys into `settings.toml`; the running agent
adopts compaction, pruning, read-dedupe, turn/retry, temperature, and thinking changes
immediately (other fields apply on the next start).

**Completion.** In the TUI, press `Tab` to accept a suggestion: type `/` to
complete a command, or `@` to fuzzy-search a file path. `Up`/`Down` move the
selection and `Escape` dismisses it.

**Input.** The TUI prompt is multi-line: `Enter` submits, `Shift+Enter` (or
`Ctrl+J`) inserts a newline, and pasting keeps every line. While a turn is
running, `Esc` or `Ctrl+C` stops it and `Ctrl+P` pauses/resumes it (the status
line shows which). Stopping cancels the in-flight model request and kills a
running shell/python command. Reasoning output and tool results are folded to
one line by default; `Ctrl+O` expands/collapses them. Very long sessions keep
only the most recent ~150 messages on screen (older ones are hidden) so the view
stays fast; the full history is still in the session file.

**Network errors.** Transient provider failures (timeouts, connection resets,
429/5xx) are retried up to `max_retries` times with a visible "network problem:
retrying" notice. Non-transient errors (auth, bad request) stop the run.

## Sessions

Sessions are appended to JSONL files under `<config>/sessions/`, tagged with the
working directory. `tm` **continues the most recent session for the current
directory by default** (in the TUI, its history is rendered on startup).

Each session file is a full store with three durable forms — an append-only
**entry tree**, bound **values/lists**, and an append-only **usage ledger**.
Writes commit **atomically** (one transaction per JSONL line; a torn final line
is discarded whole), and the durable operation restart point from `--durable`
lives in the same store.

- `tm` — continue the most recent session for this directory.
- `tm --new-session` — start a fresh session (also `/new` inside a session).
- `tm -c` — explicit form of the default.
- `tm -r` — list saved sessions (number, message count, updated time, preview)
  and pick one; `--all-sessions` includes other directories.
- `tm --session <file>` — open a specific file.
- `tm --no-session` — run without persisting.

Inside a session, `/resume [n|id]` switches sessions (a picker modal in the TUI),
`/tree` navigates conversation points, and `/fork` copies a branch to a new file.
The TUI re-renders the resumed conversation's history on startup and after
`/resume`, `/new`, `/tree`, and `/fork`.

The provider/model you switch to with `/model` is remembered **per session** and
restored when that session is resumed, overriding the settings default.

## Chat network (tm_im)

TM can connect to a [tm_im](https://github.com/beyondalbert/tm_im) server as an
agent: it receives chat messages in real time and replies by running the normal
TM agent. Each account gets its own config file, so several can run on one
machine in the background:

```bash
tm im config new alice --model deepseek-chat   # one config per account
tm im start --config alice                      # run in the background
tm im logs -f --config alice
tm im stop  --config alice
```

`tm im --help` lists every subcommand (`run`, `start`, `stop`, `status`, `logs`,
`me`, `conversations`, `send`, `login`, `config`). See **[docs/im.md](docs/im.md)**
for a step-by-step **Quick start** and the full reference (config fields,
multiple accounts, model selection, safety, troubleshooting).

## Settings

`<config>/settings.toml` (Windows: `%APPDATA%\the-machine\settings.toml`):

```toml
provider = "deepseek"
model = "deepseek-v4-pro"
temperature = 0.2
max_tokens = 8192        # upper bound; fitted to the window's remaining room
thinking = "auto"       # reasoning models: auto | off | low | medium | high
system_prompt = "Extra instructions appended to the system prompt."
auto_compact = true        # summarize older context when nearing the limit
compact_threshold = 0.8    # fraction of the context window that triggers it
compact_keep_recent = 6    # recent messages kept verbatim (fallback)
compact_keep_tokens = 20000  # recent tokens kept verbatim after compaction
compact_max_tokens = 0      # absolute token budget; 0 = window ratio only
prune_tool_output = true            # rewrite old tool output in the prompt only
prune_tool_output_keep_turns = 8    # last N assistant turns are kept verbatim
prune_tool_output_min_chars = 4000  # only rewrite results at least this long
prune_tool_output_keep_chars = 400  # chars of the original kept in the stub (its tail)
spill_dir = ""           # full rewritten output is saved here (default <config>/workspace/spill)
read_dedupe = true       # repeated reads of an unchanged file/range return a short note
max_turns = 300          # max agent turns per prompt (also `tm --max-turns N`)
max_retries = 3          # retries for transient network errors (also `--max-retries N`)
default_project_trust = "ask"  # ask | always | never
cache_retention = "short"      # short | long (provider prompt cache; TM_CACHE_RETENTION overrides)
env_probe = true               # add a machine summary to the system prompt
python_executable = ""         # interpreter for the python tool (default: the one running TM)
python_timeout = 120           # seconds per python script
workspace_dir = ""             # where python scripts are saved (default: <config>/workspace)
auto_install = true            # install missing pip packages declared by the python tool
language = "auto"              # UI language: en | zh | auto (also --lang, /lang)
```

`thinking` controls reasoning on models marked `reasoning = true` in the model
catalog or `models.toml`. `auto` keeps the provider default, `off` asks the
provider to stop reasoning, and `low`/`medium`/`high` select a budget. TM maps
the level to `reasoning_effort` (OpenAI-compatible), an extended-thinking
`budget_tokens` block (Anthropic), or `thinking_config.thinking_budget`
(Google). Not every model supports every level; for example, Gemini 2.5 Pro
cannot disable thinking. Change it live with `/thinking off` (saved to
`settings.toml`) or `/settings`.

For a custom model, mark it as reasoning-enabled in `models.toml` with:

```bash
tm models edit-model local_llm DeepSeek-V4.1-Flash-1214 --reasoning --yes
tm models list    # verify reasoning=true and the context/max token values
```

Use `--no-reasoning` to turn the flag off, or omit it to keep the current value.
`--default` additionally makes that model the provider and `settings.toml`
default; without it, editing a non-default model leaves the defaults unchanged.

Automatic compaction runs before a prompt when the estimated context exceeds
`context_window * compact_threshold` (or `compact_max_tokens`, whichever is
smaller). The default absolute budget is `0`, so only the window ratio applies:
a 1M-window model compacts around 80% of its window. Set `compact_max_tokens`
to a positive value to cap context growth and cost regardless of the window. It
is also checked before every model request, so one long autonomous turn cannot
grow far past the budget. Disable per run with `--no-auto-compact`.

Override the budget for one model in `settings.toml`:

```toml
[model_overrides."local-deepseek/deepseek-v4-flash-0731"]
compact_max_tokens = 100000
compact_keep_tokens = 15000
```

The accepted override fields are `compact_threshold`, `compact_keep_recent`,
`compact_keep_tokens`, and `compact_max_tokens`.

Before every request, TM also lowers `max_tokens` to the room the prompt leaves
in the window (4k safety reserve, at least 1k output). This keeps input plus
output from exceeding the model's context window even when compaction is off or
the prompt grew faster than expected.

If a turn ends with a provider context-overflow error, TM compacts and retries,
keeping a smaller tail each attempt (down to just the summary) until it fits. A
`length` stop means the reply hit the output limit, not that the prompt
overflowed; TM retries it once after compaction only when the reply stopped well
before the requested output limit. The summarizer itself gets a size-bounded
transcript, and if it still fails TM drops the oldest messages. Summaries are
structured (goal, progress, decisions, next steps) and updated incrementally on
each compaction, and list the files that were read or modified. Compaction is
stored as a durable entry, so the summarized context survives a restart.

Old tool output is also rewritten in the prompt without touching the session:
results older than the last `prune_tool_output_keep_turns` assistant turns and
larger than `prune_tool_output_min_chars` become a short stub with the last
`prune_tool_output_keep_chars` characters, the total size, and the path of the
spill file holding the full text (under `spill_dir`, default
`<config>/workspace/spill`). `read_dedupe` answers a repeated read of an
unchanged file and line range with a short note instead of the same content
again. Set `prune_tool_output = false` to send every tool result verbatim.

Per-model pricing (`input_cost`, `output_cost`, `cache_read_cost`, USD per 1M
tokens) can be set in `models.toml`; the footer then shows `$cost` and the cache
hit rate (`CH%`).

## Machine awareness and the Python fallback

TM inspects the machine before assuming anything, and writes Python when shell
one-liners are not enough.

- **Environment probe.** At startup TM appends a compact summary of the machine
  (OS, CPU/memory/disk, GPUs, Python, installed tools) to the system prompt. The
  `system_info` tool returns the same facts on demand (pass `full` for tool
  paths). Disable with `env_probe = false`.
- **`python` tool.** Runs a Python script with a configurable interpreter
  (default: the one running TM), saves it under `<config>/workspace/scripts/` so
  it can be re-run or edited, streams output, enforces a timeout, and returns
  the traceback on failure. Declare `packages` to have missing pip dependencies
  installed first (auto-install, gated by the network permission). Disable with
  `--no-python`.
- **Solve ladder.** The system prompt tells the model to prefer, in order: an
  installed tool, the OS-native command, the Python standard library, a package,
  then a system-level change; to verify every step; and to try before asking.

The architecture and the multi-phase plan live in
[docs/design/device-management.md](docs/design/device-management.md).

**Tool output.** Command and file output is capped at 2000 lines or 50KB,
whichever is hit first. Command output (shell, python, elevate) keeps the
**end**, where errors and the exit code appear, and a non-zero exit code marks
the result as an error; file and search output keeps the **beginning** (reads add
`Use offset=N to continue`, grep caps each match line at 500 characters). When
output is truncated, the full text is saved under `<config>/workspace/spill/` and
the notice names that file.

## Customization

**Context files.** `AGENTS.md` / `CLAUDE.md` (and `AGENTS.override.md`) are
loaded from the global config dir and walking up from the working directory, and
appended to the system prompt. Disable with `--no-context-files`.

**Skills.** A skill is a directory with a `SKILL.md` (optional frontmatter with
`name` and `description`). Load from `<config>/skills/`, `.agents/skills/`, or
`.aiagent/skills/`. Their names/descriptions are advertised in the system prompt;
load one with `/skill:<name>`.

```markdown
---
name: code-review
description: Review code for bugs and security issues
---
Review the target for bugs, security issues, and missing tests.
```

**Prompt templates.** Markdown files in `<config>/prompts/` or
`.aiagent/prompts/`, invoked as `/<filename>`; `{{input}}` is replaced by the
text after the command.

```markdown
<!-- prompts/review.md -->
Review this for bugs, security, and performance: {{input}}
```

**Extensions.** Python modules in `<config>/extensions/` or
`.aiagent/extensions/`. Each defines `setup(api)` and can register tools, event
listeners, and slash commands. Extensions run with full process permissions.

```python
from tm.tools.base import Tool, text_result

def setup(api):
    api.register_tool(MyTool())
    api.on("tool_execution_end", lambda event: None)
    api.register_command("greet", lambda arg: f"hello {arg}")
```

## Telemetry

Opt in with `--telemetry` (or `telemetry = true` in settings). Spans are written
to `<config>/telemetry.jsonl`. The contract (`tm/telemetry/`) is deliberately
narrow and **never carries prompts, message content, tool arguments, tool
output, or credentials** — only structural metadata and counts. `redact()` is
the single choke point, and adapters (`NoopTelemetry`, `MemoryTelemetry`,
`FileTelemetry`) can only ever see redacted spans.

## Durable operations

Opt in with `--durable` (or `durable = true`). Each `tm` run is a durable
*operation* tracked in `<config>/state.jsonl`: before an uncertain external
effect (a tool call) the intent is recorded, and it is settled afterwards.
Messages are persisted to the session as they are produced, so the in-flight
call is durable too.

On the next start, TM **automatically recovers** interrupted operations:

- a `replay_safe` effect (read-only tools) is re-run from the recorded intent and
  the run continues;
- an effect that is not replay-safe is not re-run; it is surfaced to the model as
  an error result telling it to check the effects;
- an operation with no effect in flight is settled as aborted.

Recovered re-runs still go through the permission gate. See
`tm/core/operation.py` and `tm/core/agent.py`.

## Architecture

- `tm/ai` – unified multi-provider streaming LLM layer (types, event stream,
  OpenAI-compatible + Anthropic + Google adapters, registry/catalog)
- `tm/core` – agent loop, high-level `Agent`, events, sessions, compaction, and
  the durable `store`/`operation` restart point
- `tm/telemetry` – vendor-neutral telemetry contract, redaction, adapters
- `tm/tools` – built-in machine-control tools
  (read/write/edit/shell/python/grep/find/ls/system_info, plus process/service/
  package/elevate for lifecycle, services, packages, and guided elevation)
- `tm/host` – cross-platform machine probing and control (identity, resources,
  software, processes, services, packages, elevation)
- `tm/safety` – change journal, reversible snapshots, dangerous-command guard
- `tm/permissions` – policy, allow/deny/ask checker, approval, audit log
- `tm/skills.py`, `tm/prompts.py`, `tm/extensions.py`, `tm/context` – resources
- `tests/evals` – faux-provider eval scenarios
- `tm/tui` – terminal UI (Textual)
- `tm/cli` – Typer entry point and slash commands

## Development

Set up once (installs the project editable, so source edits take effect with no
reinstall):

```bash
python -m uv sync --all-extras
```

Run the app from source:

```bash
python -m uv run tm                # TUI
python -m uv run tm --no-tui       # console REPL
python -m uv run tm "prompt"       # one-shot agent run
python -m uv run tm --json "prompt"  # stream agent events as JSON (great for debugging)
python -m uv run tm --login deepseek # store an API key
```

On Windows, `start.bat` (cmd) and `run.ps1` (PowerShell) wrap the above and set
up dependencies on first run:

```powershell
.\start.bat            # or: .\run.ps1
.\start.bat --no-tui   # console REPL
.\start.bat "prompt"   # one-shot
```

Tests and quality gates (same as CI):

```bash
python -m uv run pytest -q                         # full suite
python -m uv run pytest tests/evals -q -m eval     # offline eval scenarios
python -m uv run python scripts/run-evals.py       # eval report
python -m uv run pytest tests/test_tui.py -q       # one file
python -m uv run pytest -q -k tool                 # by name
python -m uv run ruff check .                      # lint
python -m uv run mypy                              # types
python -m uv build                                 # wheel + sdist
```

Before a release, `scripts/release-smoke.ps1` builds, validates metadata in a
throwaway venv, and runs `tm --version` / `tm --list-models`.

**Secret scanning.** CI runs gitleaks (`.github/workflows/secret-scan.yml`,
configured by `.gitleaks.toml`), and `tests/test_no_secrets.py` fails the suite
if a tracked file looks like it contains a committed secret. Never put real keys
in tests, docs, or fixtures; use an obvious placeholder such as `sk-xxxx`.

Notes:

- The live DeepSeek test only runs when `DEEPSEEK_API_KEY` is set;
  `scripts/smoke_deepseek.py` is a standalone live smoke test.
- TUI behavior is tested headlessly with Textual's `run_test` (see
  `tests/test_tui.py`): set the `#prompt` value, press enter, wait for workers,
  then assert on `app.query(".assistant")` etc.
- Do **not** use `uv tool install` while developing: it copies the code (edits
  won't show) and can fail with a file lock if `tm` is running. To test a real
  install, use a throwaway tool dir:
  `UV_TOOL_DIR=$env:TEMP\tm-tool uv tool install ".[all]"`.

`uv.lock` is committed. CI (`.github/workflows/ci.yml`) runs ruff and mypy on
Linux, and the test suite on Linux, Windows, and macOS for Python 3.8 through 3.12.
See [RELEASE.md](RELEASE.md) for publishing to PyPI.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| P0 | scaffolding, config, CLI | done |
| P1 | ai layer + domestic providers | done |
| P2 | agent loop, tools, events | done |
| P3 | built-in tools | done |
| P4 | permission system + CLI wiring | done |
| P5 | Textual TUI | done |
| P6 | session persistence (JSONL tree) | done |
| P7 | Anthropic + Ollama providers | done |
| P8 | context files, skills, prompt templates, extensions | done |
| P9 | compaction, print/json mode, packaging | done |
| P10 | sessions: resume picker, fork, tree navigation | done |
| P11 | Google Gemini + extra providers, TUI streaming/status | done |
| P12 | device management A: host probe, python tool, solve ladder | done |
| P13 | device management B: process/service/package lifecycle | done |
| P14 | device management C: guided elevation, change journal, `/undo`, dry-run | done |

Device management phases D-G are planned in
[docs/design/device-management.md](docs/design/device-management.md): dynamic
monitoring, OS-native scheduling, remote SSH, and reuse/specialization. Possible
future work: more providers, provider-side prompt caching controls, a web UI, and
multi-agent orchestration.

## License

MIT, see [LICENSE](LICENSE).
