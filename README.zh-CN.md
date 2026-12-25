[English](README.md) | [简体中文](README.zh-CN.md)

# The Machine (TM)

[![PyPI](https://img.shields.io/pypi/v/the-machine.svg)](https://pypi.org/project/the-machine/)
[![Python versions](https://img.shields.io/pypi/pyversions/the-machine.svg)](https://pypi.org/project/the-machine/)
[![CI](https://github.com/beyondalbert/tm/actions/workflows/ci.yml/badge.svg)](https://github.com/beyondalbert/tm/actions/workflows/ci.yml)

一个可以控制你本机、可扩展且由策略控制的本地 AI Agent。

TM 是一个用 Python 编写的 Agent 框架，架构借鉴自 [pi](../pi)，并围绕文件系统、
Shell 与网络访问的可配置 allow/deny/ask 策略重新构建。

## 状态

核心 Agent、多 Provider、内置工具、权限系统与 CLI 均已可用。详见文末阶段表。

## 安装

`the-machine` 已发布到 [PyPI](https://pypi.org/project/the-machine/)。推荐使用
[uv](https://docs.astral.sh/uv/)（它也能顺带帮你安装 Python）。

先安装 uv（仅一次）：

```powershell
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows 上请按上面的写法在子进程里执行：单独用 `irm ... | iex` 会在当前会话中
运行安装脚本，其内部的 `exit 1` 会在你读到报错前就把窗口关掉。

### 安装 `tm` 命令（推荐）

```bash
uv tool install "the-machine[all]"
uv tool update-shell   # 将工具目录加入 PATH，之后重开终端
tm --help
```

或在虚拟环境中用 pip：

```bash
pip install "the-machine[all]"
```

`[all]` 会安装 Anthropic、Google 与 TUI 的可选依赖。若做最小安装可去掉它（此时仅支持
OpenAI 兼容 Provider；`--tui` 还需额外安装 `textual`）。

### 从源码安装

```bash
uv tool install "the-machine[all] @ git+https://github.com/beyondalbert/tm"
# 没有 git 时：
uv tool install "the-machine[all] @ https://github.com/beyondalbert/tm/archive/refs/heads/main.tar.gz"
```

### 从克隆仓库安装（开发）

```bash
git clone https://github.com/beyondalbert/tm
cd tm
uv sync --all-extras
uv run tm --help
```

### 首次运行

```bash
tm --login deepseek        # 保存 API Key（输入可见）
tm "list the files in this folder"
```

需要 Python 3.8+，uv 会自动安装合适的解释器。Google provider 需要 Python 3.9+，TUI 需要 3.8.1+。

想直接复制配置（key、模型、推荐的 `settings.toml`），见
**[docs/quickstart.zh-CN.md](docs/quickstart.zh-CN.md)**。

### 更新

```bash
tm --update
```

`tm --update` 会检查 PyPI 并原地升级。它使用当前环境对应的安装器（uv tool、pipx 或 pip），
**不依赖 uv**。Windows 上运行中的 `tm.exe` 无法替换自身，因此升级会在一个分离的后台助手进程里
执行（日志：`<config>/update.log`）；退出 tm，完成后再启动即可。

## Provider

多 Provider 通过官方 SDK 适配。优先支持国内厂商（DeepSeek、Qwen、Kimi、智谱 GLM），
其次是 OpenAI 以及任意 OpenAI 兼容端点（Ollama、vLLM、LM Studio）。

设置好对应 Provider 的 API Key 后运行：

```powershell
$env:DEEPSEEK_API_KEY = "sk-..."
python -m uv run tm "list the files in this folder"
```

### API Key 设置在哪里

三种方式，按便捷程度排序：

1. **存一次（推荐）**。输入时可见（便于确认），保存到凭据文件：

   ```powershell
   python -m uv run tm --login deepseek
   ```

   保存后会回显一个脱敏预览（例如 `sk-000...0000 (35 chars)`），便于确认是否输入正确。

   保存位置为 `<config>/credentials.toml`：
   - Windows：`%APPDATA%\the-machine\credentials.toml`
   - Linux/macOS：`~/.config/the-machine/credentials.toml`

   文件内容形如：

   ```toml
   [providers]
   deepseek = "sk-..."
   qwen = "sk-..."
   ```

2. **环境变量**（当前会话或永久）：

   ```powershell
   # 仅当前终端
   $env:DEEPSEEK_API_KEY = "sk-..."
   # 永久（之后需重开终端）
   [Environment]::SetEnvironmentVariable("DEEPSEEK_API_KEY", "sk-...", "User")
   ```

3. **自定义配置目录**：设置 `TM_CONFIG_DIR` 可覆盖默认目录。

保存的凭据优先于环境变量。

Provider 与对应环境变量：

| Provider | Id | 环境变量 | 默认模型 |
|---|---|---|---|
| DeepSeek | `deepseek` | `DEEPSEEK_API_KEY` | deepseek-v4-pro |
| Qwen（DashScope） | `qwen` | `DASHSCOPE_API_KEY` | qwen-plus |
| Moonshot（Kimi） | `moonshot` | `MOONSHOT_API_KEY` | moonshot-v1-32k |
| Zhipu（GLM） | `zhipu` | `ZHIPUAI_API_KEY` | glm-4-plus |
| SiliconFlow | `siliconflow` | `SILICONFLOW_API_KEY` | DeepSeek-V3 |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` | claude-3-5-sonnet-latest |
| Google Gemini | `google` | `GEMINI_API_KEY` | gemini-2.0-flash |
| OpenAI | `openai` | `OPENAI_API_KEY` | gpt-4o |
| Groq | `groq` | `GROQ_API_KEY` | llama-3.3-70b-versatile |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` | claude-3.5-sonnet |
| Together AI | `together` | `TOGETHER_API_KEY` | Llama-3.3-70B |
| xAI | `xai` | `XAI_API_KEY` | grok-2-latest |
| Ollama（本地） | `ollama` | – | qwen2.5:7b |

Anthropic 与 Google 使用官方 SDK；其余使用 OpenAI 兼容适配器。`ollama` 等本地服务
无需 Key。

列出模型：`tm --list-models`。

### 自定义 Provider 与模型

在 `<config>/models.toml`（Windows：`%APPDATA%\the-machine\models.toml`）里定义自己的
provider（任意 OpenAI 兼容、Anthropic 或 Google 端点）或额外模型。它会合并到内置目录之上，
`tm --list-models` 与 `/model` 会直接生效，无需改代码。

交互式命令会自动写入这些文件：

```bash
tm models add                 # 添加自定义 OpenAI 兼容模型（本地或托管均可）
tm models edit local          # 修改 provider 字段（base URL、key 环境变量、默认模型）
tm models edit-model local my-model --reasoning  # 修改单个模型的元数据
tm models delete local        # 删除 provider（若为默认则一并清除）
tm models list                # 查看 provider 及每个模型的元数据
tm models sync deepseek       # 拉取该渠道的 /models 列表，替换过期模型
tm models sync deepseek --append  # 只追加新模型，保留服务端未返回的条目
```

`tm models edit-model <provider> <model>` 只修改指定的已有模型条目，除非显式传
`--default`，否则不会改动 provider 默认模型和 `settings.toml`。`--reasoning` /
`--no-reasoning` 设置模型的 `reasoning` 标记，不传则保留原值；`--context-window`、
`--max-tokens`、`--rename` 修改其它模型字段。`tm models list` 会显示每个模型的
`reasoning`、`context`、`max_tokens` 以及 `[default]` 标记。

`sync` 默认写入 `models_mode = "replace"`，以服务端列表为准，因此上游已下线的
模型会从 `tm --list-models` 中消失。仍然存在的模型会保留原有的上下文窗口、
输出上限、价格和自定义字段。如果服务端的 `/models` 响应包含推理能力字段
（例如 OpenRouter 的 `supported_parameters`、Google 的 `thinking`，或通用的
`reasoning` / `supports_reasoning`），`sync` 也会同步模型的 `reasoning` 标记；
服务端未返回时保留现有值，新模型默认 `false`，可用
`tm models edit-model <provider> <model> --reasoning` 手动设置。

```toml
[providers.myprovider]
name = "My Provider"
api = "openai-completions"          # 或 anthropic-messages / google-generative-ai
base_url = "https://api.example.com/v1"
api_key_env = "MYPROVIDER_API_KEY"  # 名字，或名字列表
default_model = "my-model"

[[providers.myprovider.models]]
id = "my-model"
context_window = 32768
max_tokens = 4096
input_cost = 0.5        # 可选：USD / 百万 token
output_cost = 1.5
cache_read_cost = 0.05

# 给内置 provider 追加或覆盖模型
[[providers.deepseek.models]]
id = "deepseek-v4-lite"
context_window = 65536
```

若要忽略内置模型列表、只使用上面列出的条目，在 provider 表里加
`models_mode = "replace"`（必要时同时更新 `default_model`）。`tm models sync`
会自动写入这个标记。

用 `tm --login myprovider` 保存密钥，或设置上面命名的环境变量。
用 `/model my-model` 或 `tm --model my-model` 切换到自定义模型。

## 运行模式

| 命令 | 行为 |
|---|---|
| `tm` | 交互式 TUI（Textual），带工具与权限 |
| `tm "prompt"` | 一次性执行 |
| `tm --no-tui` | 使用普通控制台 REPL（不用 TUI） |
| `tm --tui` | 强制使用 TUI（交互时默认） |
| `tm --tui-inline` | 以内联方式绘制 TUI（不切换备用屏幕）；SSH/Xshell 显示异常时尝试 |
| `tm --terminal-info` | 打印终端类型、编码、尺寸和会话诊断 |
| `tm --read-only` | 仅启用 read/grep/find/ls 工具 |
| `tm --no-python` | 禁用 python 工具（保留 shell） |
| `tm --dry-run` | 只预览将要发生的变更，不真正修改本机 |
| `tm --no-tools` | 纯对话，不控制本机 |
| `tm --yolo` | 自动批准所有操作 |
| `tm -p` | 一次性，无提示时读取 stdin |
| `tm --json` | 以 JSON Lines 输出 Agent 事件（便于集成） |
| `tm -c` | 继续本目录最近的会话（默认行为） |
| `tm --new-session` | 新建会话，而不是继续最近的会话 |
| `tm -r` | 选择已保存的会话恢复（`--all-sessions` 含其它目录） |
| `tm --no-extensions` | 不加载 `.aiagent/extensions` |
| `tm --no-auto-compact` | 关闭自动上下文压缩 |
| `tm --max-turns N` | 每次提示的最大回合数（默认 300） |
| `tm --max-retries N` | 瞬时网络错误的重试次数（默认 3） |
| `tm --lang en\|zh\|auto` | 界面语言（默认取设置） |
| `tm --telemetry` | 将脱敏 span 写入 `<config>/telemetry.jsonl` |
| `tm --durable` | 为每次运行在 `<config>/state.jsonl` 持久化重启点 |
| `tm --no-mouse` | 让终端接管鼠标选择/复制 |
| `tm --approve` | 本次运行信任项目本地文件（`-a`） |
| `tm --no-approve` | 本次运行忽略项目本地文件（`-na`） |
| `tm serve --stdio` | 以 JSON-RPC 把 TM 暴露给其他工具（可嵌入） |
| `tm mcp-serve` | 作为 MCP 服务器提供 `tm_run` 工具 |
| `tm acp` | 以 Agent Client Protocol（编辑器子集）提供服务 |

上下文文件（`AGENTS.md` / `CLAUDE.md`，从当前目录向上查找，外加全局配置目录）会追加到
系统提示词。用 `--no-context-files` 关闭。

当 stdout 不是终端（被管道/重定向）、`TERM` 为 `dumb`、终端过小或未安装 `textual` 时，
`tm` 会自动回退为控制台 REPL。Windows 控制台不使用 `TERM`，因此即使未设置也会正常进入 TUI。

**终端兼容性（SSH / Xshell / SecureCRT）。** TUI 会强制以 UTF-8 输出，否则服务器
locale 为 `zh_CN.GBK` 时，制表符和中文会让渲染线程报错并冻结画面。它还会把 `TERM=xterm`
自动提升为 **256 色**：否则 Rich/Textual 只用 16 色，Xshell 下文字和背景可能混在一起。
可用 `TM_TUI_COLOR_SYSTEM=16|256|truecolor`（或直接设 `TEXTUAL_COLOR_SYSTEM`）覆盖；
`tm --terminal-info` 会显示检测到的 `TERM`、编码、尺寸、色彩系统和会话类型。两个可靠的
兜底方式：`tm --tui-inline` 以内联方式绘制 TUI、不切换备用屏幕（也可设 `TM_TUI_INLINE=1`）；
`tm --no-tui` 使用纯控制台 REPL。在 `tmux` 里运行也是终端全屏重绘异常的常用规避方法。

**复制文本。** TUI 会捕获鼠标以便内置选择与滚动。按住拖动选中文字后按 `Ctrl+Shift+C` 复制。
复制走**系统真实剪贴板**（Windows 用 `clip`/`Set-Clipboard`，macOS 用 `pbcopy`，Linux 用
`wl-copy` 或 `xclip`/`xsel`），不支持的终端再退回 OSC52。没有选中内容时，`Ctrl+Shift+C`
会复制最后一条回复；也可用 `/copy [n]` 复制倒数第 n 条回复。如果没有效果（有些终端会拦截
`Ctrl+Shift+C`），用 `--no-mouse` 启动 TUI，改用终端自带的选择（多数终端为 Shift+拖动）。
可在 settings 里设 `mouse = false` 使其成为默认。

## 嵌入（`tm serve` / `tm mcp-serve` / `tm acp`）

其他工具（编辑器、桌面应用、CI 脚本、其他 agent）可以通过进程边界驱动 TM，
而不必接管终端：

```bash
tm serve --stdio --mode policy --max-sessions 4
```

- 传输：JSON-RPC 2.0，一行一个 JSON，走 stdin/stdout；stdout 只放协议，诊断走 stderr。
- 方法：`initialize`、`prompt`、`cancel`、`steer`、`followUp`、`approve`、
  `session/create|open|list|fork|set-model|compact|undo|close`、`session/info`、
  `providers/list`、`models/list`、`shutdown`。
- 通知：`event`（所有 `AgentEvent`）、`turn/end`（状态、最终文本、停止原因、用量、
  带 diff 的 `changedFiles`）、以及启用审批桥时的 `permission/request`。
- 每个会话有独立的 cwd、工具白名单和访问模式（`normal` / `read-only` / `dry-run`）；
  `session/undo` 通过 `/undo` 同一份变更日志回滚。
- 审批由启动参数决定，宿主只能收窄、不能放宽：`--mode policy`（默认，ask 直接拒绝）、
  `host`（转给宿主，超时拒绝）、`yolo`（全部放行并记入审计）。审计里会写明
  `host decision`，不会把自动化审批伪装成人批准。

`tm mcp-serve` 给 MCP 宿主一个 `tm_run {prompt, cwd?, idempotencyKey?}` 工具；
`tm acp` 提供 ACP 子集（`initialize`、`session/new`、`session/prompt`、
`session/cancel`、`session/update`、`session/request_permission`）。

Python SDK：

```python
from tm.sdk import TmClient

async with TmClient.connect(cwd=".") as client:
    session = await client.create_session(access="read-only")
    result = await (await session.prompt("解释 src/tm/tools")).wait()
    print(result.status, result.text, [c.path for c in result.changed_files])
```

模型可以由宿主选择（`session/create {"model": ...}`、`session/set-model`）。
密钥默认不走协议：由宿主在启动时通过环境变量注入，或使用宿主自己的
`TM_CONFIG_DIR`（先用 `tm --login` 写入），或沿用用户已有配置。
如果宿主是在启动之后才拿到密钥（IDE 设置弹窗、按租户取 vault、轮换），
用 `tm serve --allow-host-credentials` 启动后调用 `credentials/set` /
`credentials/clear`：默认只存在内存，`persist: true` 才落盘；返回掩码而回显
密钥；已在运行的会话会立刻切到新密钥构建的 provider。
`providers/list` 只返回布尔值；没有可用模型时 `tm serve` 仍会启动
（`session: null` + `warnings`），宿主可以引导用户配置 provider。

如果 TM 是嵌进别人产品里的（终端用户完全感知不到 TM、也没有地方配置 TM），
用 `--config-dir` 按租户隔离、由产品侧选模型/注入密钥，并用
`session/create {"instructions": ...}` 注入产品人设，见指南
[§8 白标嵌入](docs/embedding-guide.md#8-white-label-embedding-the-end-user-never-sees-tm)。

对接流程（JSON-RPC 循环、SDK、MCP、ACP、密钥设置、重连与检查清单）见
**[docs/embedding-guide.md](docs/embedding-guide.md)**；完整协议、错误码、
安全模型与未实现项见 **[docs/design/embedding.md](docs/design/embedding.md)**。

## 权限

每一项文件、Shell、网络操作都会依据策略评估。拒绝规则优先，其次允许规则，最后是默认决策。
**所有操作默认放行**（`default = "allow"`、`default_read = "allow"`），除非规则另行指定，
访问不需要用户授权。将 `default = "ask"` 或添加 `ask` 规则可恢复询问；输入 `a`（always）会
记住**作用域**并持久化到 `<config>/approvals.json`，重启后仍有效。所有决策写入
`<config>/audit.jsonl`。

会话内想减少弹窗：`/auto on`（TUI 为 `Ctrl+Y`）会对所有未被显式拒绝的操作自动放行，`/auto off`
恢复询问；`tm --yolo` 则以该模式启动。内置的危险命令清单**始终询问且不记忆**，`elevate` 同样
如此。

策略文件会合并 `<config>/policy.toml`（全局）与 `<cwd>/.aiagent/policy.toml`（项目）。
示例：

```toml
default = "allow"        # 写、Shell、网络（设为 "ask" 则要求授权）
default_read = "allow"   # 读（设为 "ask" 则要求授权）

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

文件规则是**目录级**的：规则里写目录（`src`、`src/` 或 `src/**`）会覆盖其下所有内容，
可以按文件夹控制而不是逐个文件。当策略未决（`ask`）而你回答 `a`（always）时，TM 记住的是
**作用域**：文件操作记住所在文件夹，Shell 命令记住**程序名**（`git` 覆盖 `git status`、
`git log` 等），网络记住主机。

注意：Shell 命令是**按文本匹配**的。TM 无法可靠阻止某条 Shell 命令发起网络请求；
若需要硬性网络边界，请使用沙箱/容器。

**项目信任。** 项目本地中**能执行代码或改变策略**的资源（`.aiagent/extensions`、
`.aiagent/skills`、`.aiagent/prompts`、`.agents/skills`、`.aiagent/policy.toml`、
`.aiagent/SYSTEM.md`）只有在信任该目录后才会加载。首次使用时 TM 会询问，决定保存在
`<config>/trust.json`，并支持 `--approve`/`--no-approve`、`/trust [off]` 以及
`default_project_trust`（`ask` | `always` | `never`）。`AGENTS.md` 等上下文文件不受信任门限制。
非交互模式（`-p`、`--json`、`tm serve`）不询问；策略中标记为 `ask` 的操作会被拒绝，
可用 `deny` 规则限制其可执行的操作。

**变更与撤销。** 会产生变更的工具会向 `<config>/changes/changes.jsonl` 追加记录：文件
写入/编辑会快照旧内容，包安装与服务启停会记录足以回退的信息，因此 `/undo [n]` 可恢复
之前的状态。危险 Shell 命令（内置拒绝清单）始终需要一次显式、不可记忆的确认；`elevate`
永远不会被自动批准或记住。用 `tm --dry-run` 预览变更而不实际执行。

## 交互命令

在 `tm`（Agent REPL 或 TUI）内输入 `/` 触发命令：

| 命令 | 说明 |
|---|---|
| `/help` | 列出命令 |
| `/model [pattern]` | 列出模型或切换模型 |
| `/new` | 新建会话 |
| `/session` | 显示当前会话 id/路径 |
| `/resume [n\|id]` | 恢复已保存会话（不带参数弹出选择器） |
| `/tree [n]` | 列出对话节点，或从第 n 个节点分支 |
| `/fork [n]` | 将该会话（第 n 个节点）分叉为新文件 |
| `/compact [note]` | 摘要较早的上下文 |
| `/recover` | 恢复被中断的持久化操作 |
| `/undo [n]` | 回退最近 n 个可逆变更 |
| `/copy [n]` | 复制倒数第 n 条回复到剪贴板 |
| `/lang [en\|zh\|auto]` | 设置界面语言 |
| `/thinking [级别]` | 设置思考级别（auto/off/low/medium/high） |
| `/settings` | 交互修改 settings.toml |
| `/skills` | 列出可用技能 |
| `/skill:<name>` | 将技能载入对话 |
| `/prompts` | 列出提示词模板 |
| `/<template> [args]` | 展开提示词模板 |
| `/exit` | 退出 |

**补全。** TUI 中按 `Tab` 接受候选：输入 `/` 补全命令，输入 `@` 模糊搜索文件路径。
`Up`/`Down` 移动选择，`Escape` 关闭候选。

`/settings` 在 TUI 中打开设置面板（纯控制台为编号输入）：选择字段后，布尔值按
回车切换，数字/字符串直接输入。保存时只把改动的键合并进 `settings.toml`；压缩、
裁剪、read 去重、回合/重试次数、温度和思考级别会立即生效（其他字段在下次启动时生效）。

**输入。** TUI 输入框支持多行：`Enter` 发送，`Shift+Enter`（或 `Ctrl+J`）插入换行；
粘贴会保留每一行。运行中按 `Esc` 或 `Ctrl+C` 停止当前回合，按 `Ctrl+P` 暂停/恢复（状态行会显示）。
停止会取消进行中的模型请求，并终止正在运行的 shell/python 命令。思考内容与工具输出默认折叠为
一行，按 `Ctrl+O` 展开/折叠。超长会话只保留最近约 150 条消息在屏幕上（更早的隐藏），以保持流畅；
完整历史仍在会话文件里。

**网络错误。** 瞬时 provider 故障（超时、连接重置、429/5xx）会按 `max_retries` 自动重试，并显示
“network problem: retrying …” 提示；非瞬时错误（鉴权、请求非法）会直接停止。

## 会话

会话以 JSONL 追加写入 `<config>/sessions/`，并标注工作目录。`tm` **默认继续本目录最近的
会话**（TUI 启动时会把历史渲染出来）。

每个会话文件就是一个完整的存储，包含三种持久形态——只追加的**条目树**、绑定地址的
**值/列表**、只追加的**使用量账本**。写入是**原子提交**的（JSONL 每行一个事务；末尾被截断
的行整行丢弃），`--durable` 的持久化重启点也存在同一个存储里。

- `tm` —— 继续本目录最近的会话。
- `tm --new-session` —— 新建会话（会话内也可用 `/new`）。
- `tm -c` —— 默认行为的显式写法。
- `tm -r` —— 列出已保存会话（序号、消息数、更新时间、预览）并选择；
  `--all-sessions` 含其它目录。
- `tm --session <file>` —— 打开指定文件。
- `tm --no-session` —— 不持久化运行。

会话内可用 `/resume [n|id]` 切换会话（TUI 中为选择弹窗）、`/tree` 导航对话节点、
`/fork` 将分支复制为新文件。TUI 会在启动时以及 `/resume`、`/new`、`/tree`、`/fork`
之后重新渲染恢复出来的历史消息。

用 `/model` 切换的 provider/模型会**按会话记住**，恢复该会话时自动还原，优先于 settings 默认值。

## 聊天网络（tm_im）

TM 可以作为 agent 接入 [tm_im](https://github.com/beyondalbert/tm_im) 服务器：
实时接收聊天消息，并通过运行正常的 TM agent 进行回复。每个账号一个配置文件，
可在同一台机器上后台并行运行多个：

```bash
tm im config new alice --model deepseek-chat   # 每个账号一个配置文件
tm im start --config alice                      # 后台运行
tm im logs -f --config alice
tm im stop  --config alice
```

`tm im --help` 列出所有子命令（`run`、`start`、`stop`、`status`、`logs`、
`me`、`conversations`、`send`、`login`、`config`）。分步**快速开始**与完整说明见
**[docs/im.zh-CN.md](docs/im.zh-CN.md)**（配置字段、多账号、模型选择、安全、
故障排查）。

## 设置

`<config>/settings.toml`（Windows：`%APPDATA%\the-machine\settings.toml`）：

```toml
provider = "deepseek"
model = "deepseek-v4-pro"
temperature = 0.2
max_tokens = 8192        # 输出上限；会按窗口剩余空间自动收紧
thinking = "auto"       # 思考模型：auto | off | low | medium | high
system_prompt = "Extra instructions appended to the system prompt."
auto_compact = true        # 接近上限时自动压缩较早的上下文
compact_threshold = 0.8    # 触发压缩的上下文窗口比例
compact_keep_recent = 6    # 压缩后原样保留的最近消息数（兜底）
compact_keep_tokens = 20000  # 压缩后原样保留的最近 token 数
compact_max_tokens = 0       # 绝对 token 预算；0 表示只用窗口比例
prune_tool_output = true            # 仅在请求里改写旧工具输出（会话仍保留原文）
prune_tool_output_keep_turns = 8    # 最近 N 个 assistant 回合的输出不裁剪
prune_tool_output_min_chars = 4000  # 只裁剪长度达到该值的工具结果
prune_tool_output_keep_chars = 400  # 改写后保留的原文尾部字符数
spill_dir = ""           # 被裁剪的完整输出保存目录（默认 <config>/workspace/spill）
read_dedupe = true       # 同一会话重复读取未变化的文件/范围时只回一句提示
max_turns = 300          # 每次提示的最大回合数（也可 `tm --max-turns N`）
max_retries = 3          # 瞬时网络错误的重试次数（也可 `--max-retries N`）
default_project_trust = "ask"  # ask | always | never
cache_retention = "short"      # short | long（provider 提示缓存；TM_CACHE_RETENTION 可覆盖）
env_probe = true               # 在系统提示词中加入本机摘要
python_executable = ""         # python 工具使用的解释器（默认：运行 TM 的解释器）
python_timeout = 120           # 每个 python 脚本的超时秒数
workspace_dir = ""             # python 脚本保存目录（默认 <config>/workspace）
auto_install = true            # 自动安装 python 工具声明的缺失 pip 包
language = "auto"              # 界面语言：en | zh | auto（也可 --lang、/lang）
```

`thinking` 只对模型目录或 `models.toml` 中标记为 `reasoning = true` 的模型生效。
`auto` 使用 provider 默认；`off` 请求 provider 停止思考；`low`/`medium`/`high`
选择思考预算。TM 会把它映射为 OpenAI 兼容接口的 `reasoning_effort`、Anthropic 的
扩展思考 `budget_tokens`，或 Google 的 `thinking_config.thinking_budget`。并非所有
模型都支持所有级别（例如 Gemini 2.5 Pro 无法关闭思考）。可用 `/thinking off`
即时切换并写入 `settings.toml`，或在 `/settings` 中修改。

自定义模型可在 `models.toml` 里标记为推理模型：

```bash
tm models edit-model local_llm DeepSeek-V4.1-Flash-1214 --reasoning --yes
tm models list    # 确认 reasoning=true 以及 context/max_tokens
```

用 `--no-reasoning` 关闭该标记，不传则保留原值。加 `--default` 才会同时把该模型
设为 provider 和 `settings.toml` 的默认模型；不加时编辑非默认模型不会改动默认项。

当估算上下文超过 `context_window * compact_threshold`（或更小的 `compact_max_tokens`）时，
会在发送提示词前自动压缩。`compact_max_tokens` 默认为 `0`，即只用窗口比例：1M 窗口的
模型大约在 80% 时压缩。把它设为正数可以无视窗口大小，固定限制上下文增长和成本。
每次模型请求前也会检查，因此单个很长的自主回合不会远超预算。单次运行可用 `--no-auto-compact` 关闭。

可以在 `settings.toml` 里按模型覆盖预算：

```toml
[model_overrides."local-deepseek/deepseek-v4-flash-0731"]
compact_max_tokens = 100000
compact_keep_tokens = 15000
```

可覆盖的字段为 `compact_threshold`、`compact_keep_recent`、`compact_keep_tokens`、
`compact_max_tokens`。

每次请求前，TM 还会把 `max_tokens` 收紧到提示词在窗口里剩余空间（固定留 4k 安全
余量，输出至少保留 1k）。这样即使压缩关闭或提示词增长超出预期，输入加输出也不会超过
模型的上下文窗口。

若某回合报上下文溢出，TM 会压缩并重试，且每次保留更小的尾部（最终只留摘要）直到放得下。
`length` 只表示回复被输出上限截断，并不等于提示词溢出；只有当回复明显早于请求的输出上限
停止时，TM 才会在压缩后重试一次。总结请求本身也按窗口做了长度上限，若仍失败则直接丢弃最旧的
消息。摘要为结构化（目标、进度、决定、下一步）并在每次压缩时**增量更新**，同时附带读取/修改
过的文件清单。压缩会作为持久化条目存储，因此摘要后的上下文在重启后仍然保留。

旧工具输出只会在请求里被改写，会话中仍保留原文：早于最近 `prune_tool_output_keep_turns` 个
assistant 回合、且长度超过 `prune_tool_output_min_chars` 的结果，会被替换为一段短提示，包含原文尾部的
`prune_tool_output_keep_chars` 个字符、总长度，以及保存完整输出的 spill 文件路径（位于 `spill_dir`，
默认 `<config>/workspace/spill`）。`read_dedupe` 会对同一会话中重复读取且未变化的文件/行范围只返回
一条提示，而不是重复内容。设 `prune_tool_output = false` 可让所有工具结果原样发送。

可在 `models.toml` 里为模型设置价格（`input_cost`、`output_cost`、`cache_read_cost`，USD/百万
token），页脚随后会显示 `$cost` 与缓存命中率（`CH%`）。

## 本机感知与 Python 兜底

TM 先了解这台机器，再动手；当 shell 一行命令不够用时，会自己写 Python。

- **环境探测。** 启动时把本机摘要（OS、CPU/内存/磁盘、GPU、Python、已装工具）追加到系统
  提示词。`system_info` 工具可按需返回同样的事实（`full` 附带工具路径）。用
  `env_probe = false` 关闭。
- **`python` 工具。** 用可配置解释器（默认运行 TM 的解释器）执行脚本，保存到
  `<config>/workspace/scripts/` 以便复跑或编辑，流式输出、强制超时、失败时回传 traceback。
  声明 `packages` 可先自动安装缺失的 pip 依赖（受 network 权限约束）。用 `--no-python` 关闭。
- **解决阶梯。** 系统提示词要求模型按序选择：已装工具 → OS 原生命令 → Python 标准库 →
  Python 包 → 系统级变更，并且逐步验证、先尝试再提问。

架构与多阶段计划见 [docs/design/device-management.md](docs/design/device-management.md)。

**工具输出。** 命令与文件输出上限为 2000 行或 50KB（先到者为准）。命令输出（shell、python、
elevate）保留**末尾**（错误与退出码在这里），且**非零退出码会把结果标记为错误**；文件/搜索输出
保留**开头**（read 会给出 `Use offset=N to continue`，grep 每行最多 500 字符）。发生截断时，
完整内容保存到 `<config>/workspace/spill/`，提示会给出文件路径。

## 定制

**上下文文件。** 从全局配置目录及当前工作目录向上查找 `AGENTS.md` / `CLAUDE.md`
（以及 `AGENTS.override.md`），追加到系统提示词。用 `--no-context-files` 关闭。

**技能（Skills）。** 一个技能是包含 `SKILL.md` 的目录（可选 frontmatter，含 `name` 与
`description`）。加载位置：`<config>/skills/`、`.agents/skills/`、`.aiagent/skills/`。
其名称/描述会写入系统提示词；用 `/skill:<name>` 载入。

```markdown
---
name: code-review
description: Review code for bugs and security issues
---
Review the target for bugs, security issues, and missing tests.
```

**提示词模板。** 位于 `<config>/prompts/` 或 `.aiagent/prompts/` 的 Markdown 文件，
以 `/<文件名>` 调用；`{{input}}` 会被命令后的文本替换。

```markdown
<!-- prompts/review.md -->
Review this for bugs, security, and performance: {{input}}
```

**扩展（Extensions）。** 位于 `<config>/extensions/` 或 `.aiagent/extensions/` 的
Python 模块。每个模块定义 `setup(api)`，可注册工具、事件监听器与斜杠命令。
扩展以完整的进程权限运行。

```python
from tm.tools.base import Tool, text_result

def setup(api):
    api.register_tool(MyTool())
    api.on("tool_execution_end", lambda event: None)
    api.register_command("greet", lambda arg: f"hello {arg}")
```

## 遥测（Telemetry）

用 `--telemetry`（或 settings 里 `telemetry = true`）开启，span 写入
`<config>/telemetry.jsonl`。契约（`tm/telemetry/`）刻意收窄，**绝不携带提示词、消息内容、
工具参数、工具输出或凭据**——只有结构化元数据与计数。`redact()` 是唯一出口，适配器
（`NoopTelemetry`、`MemoryTelemetry`、`FileTelemetry`）只能看到已脱敏的 span。

## 持久化操作（Durable operations）

用 `--durable`（或 `durable = true`）开启。每次 `tm` 运行是一个持久化 *operation*，记录在
`<config>/state.jsonl`：在不确定的外部副作用（工具调用）之前先记录 intent，完成后再 settle。
消息在产生时就写入会话，所以进行中的调用也是持久的。

下次启动时，TM 会**自动恢复**被中断的 operation：

- `replay_safe` 的副作用（只读工具）会按记录重新执行，然后继续该次运行；
- 非 replay-safe 的副作用**不会**重跑，而是以错误结果告知模型去核对影响；
- 没有副作用在途的 operation 会被 settle 为 aborted。

恢复时的重跑同样会经过权限门。见 `tm/core/operation.py`、`tm/core/agent.py`。

## 架构

- `tm/ai` —— 统一的多 Provider 流式 LLM 层（类型、事件流、OpenAI 兼容 +
  Anthropic + Google 适配器、注册表/目录）
- `tm/core` —— Agent 循环、高层 `Agent`、事件、会话、压缩，以及持久化的
  `store`/`operation` 重启点
- `tm/telemetry` —— 厂商无关的遥测契约、脱敏、适配器
- `tm/tools` —— 内置本机控制工具
  （read/write/edit/shell/python/grep/find/ls/system_info，以及 process/service/
  package/elevate：进程与生命周期、服务、包管理、引导式提权）
- `tm/host` —— 跨平台本机探测与控制（身份、资源、软件、进程、服务、包、提权）
- `tm/safety` —— 变更日志、可逆快照、危险命令守卫
- `tm/permissions` —— 策略、allow/deny/ask 判定、审批、审计日志
- `tm/skills.py`、`tm/prompts.py`、`tm/extensions.py`、`tm/context` —— 资源
- `tests/evals` —— faux provider 评测场景
- `tm/tui` —— 终端界面（Textual）
- `tm/cli` —— Typer 入口与斜杠命令

## 开发

一次性初始化（以可编辑模式安装，改源码无需重装）：

```bash
python -m uv sync --all-extras
```

从源码运行：

```bash
python -m uv run tm                  # TUI
python -m uv run tm --no-tui         # 控制台 REPL
python -m uv run tm "prompt"         # 一次性执行
python -m uv run tm --json "prompt"  # 以 JSON 输出 agent 事件（调试利器）
python -m uv run tm --login deepseek # 保存 API Key
```

Windows 下可用 `start.bat`（cmd）或 `run.ps1`（PowerShell），首次运行会自动安装依赖：

```powershell
.\start.bat            # 或：.\run.ps1
.\start.bat --no-tui   # 控制台 REPL
.\start.bat "prompt"   # 一次性执行
```

测试与质量门（与 CI 一致）：

```bash
python -m uv run pytest -q                         # 全量
python -m uv run pytest tests/evals -q -m eval     # 离线评测场景
python -m uv run python scripts/run-evals.py       # 评测报告
python -m uv run pytest tests/test_tui.py -q       # 单文件
python -m uv run pytest -q -k tool                 # 按名称
python -m uv run ruff check .                      # lint
python -m uv run mypy                              # 类型
python -m uv build                                 # wheel + sdist
```

发布前用 `scripts/release-smoke.ps1` 构建、在临时 venv 校验元数据并运行
`tm --version` / `tm --list-models`。

说明：

- 需设置 `DEEPSEEK_API_KEY` 才会跑联网用例；`scripts/smoke_deepseek.py` 是独立的联网冒烟脚本。
- TUI 用 Textual 的 `run_test` 做无头测试（见 `tests/test_tui.py`）：设置 `#prompt` 值、
  回车、等待 worker 完成，再断言 `app.query(".assistant")` 等。
- 开发时**不要**用 `uv tool install`：它复制代码（改动不生效），且 `tm` 运行时可能因文件
  被占用而失败。要测真实安装，用临时目录：
  `UV_TOOL_DIR=$env:TEMP\tm-tool uv tool install ".[all]"`。

`uv.lock` 已提交。CI（`.github/workflows/ci.yml`）在 Linux 上运行 ruff 与 mypy，并在
Linux、Windows、macOS 上以 Python 3.8 到 3.12 运行测试。发布到 PyPI 见
[RELEASE.md](RELEASE.md)。

## 路线图

| 阶段 | 范围 | 状态 |
|---|---|---|
| P0 | 脚手架、配置、CLI | 完成 |
| P1 | ai 层 + 国内 Provider | 完成 |
| P2 | Agent 循环、工具、事件 | 完成 |
| P3 | 内置工具 | 完成 |
| P4 | 权限系统 + CLI 接入 | 完成 |
| P5 | Textual TUI | 完成 |
| P6 | 会话持久化（JSONL 树） | 完成 |
| P7 | Anthropic + Ollama Provider | 完成 |
| P8 | 上下文文件、技能、提示词模板、扩展 | 完成 |
| P9 | 压缩、print/json 模式、打包 | 完成 |
| P10 | 会话：恢复选择器、分叉、树导航 | 完成 |
| P11 | Google Gemini + 更多 Provider、TUI 流式/状态 | 完成 |
| P12 | 设备管理 A：本机探测、python 工具、解决阶梯 | 完成 |
| P13 | 设备管理 B：进程/服务/包生命周期 | 完成 |
| P14 | 设备管理 C：引导式提权、变更日志、`/undo`、dry-run | 完成 |

设备管理 D–G 阶段见 [docs/design/device-management.md](docs/design/device-management.md)：
动态监控、OS 原生调度、远程 SSH、复用与专精。后续可选：更多 Provider、Provider 侧提示词
缓存控制、Web UI、多 Agent 编排。

## 许可

MIT，见 [LICENSE](LICENSE)。
