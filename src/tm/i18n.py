"""Small message catalog for user-facing text (English / Chinese).

Only runtime output is translated; the system prompt and wire formats stay in
English. Set the language with the ``language`` setting, ``--lang``, or
``/lang en|zh`` at runtime. ``auto`` follows the OS locale.
"""

from __future__ import annotations

import locale
import os

LANGUAGES = ("en", "zh")

_LANG = "en"

# key: (english, chinese)
_STRINGS: dict[str, tuple[str, str]] = {
    # -- agent notices ----------------------------------------------------
    "notice.compacting": (
        "context is large (~{tokens} tokens); compacting before responding...",
        "上下文较大（约 {tokens} tokens），正在压缩后再回复…",
    ),
    "notice.compact_failed": (
        "could not summarize the context; older messages may be dropped to make room",
        "上下文压缩失败；必要时将丢弃较早的消息以腾出空间",
    ),
    "notice.overflow": (
        "context overflowed; compacting and retrying (attempt {n}, keeping {keep} recent)...",
        "上下文溢出；正在压缩并重试（第 {n} 次，保留最近 {keep} 条）…",
    ),
    "notice.network_retry": (
        "network problem: retrying in {delay}s (attempt {n}/{max})",
        "网络出现问题：{delay} 秒后重试（第 {n}/{max} 次）",
    ),
    "notice.empty_retry": (
        "the model returned no reply text; retrying in {delay}s (attempt {n}/{max})",
        "模型没有返回正文：{delay} 秒后重试（第 {n}/{max} 次）",
    ),
    "notice.length_continue": (
        "the reply hit the output token limit; continuing (attempt {n}/{max})...",
        "回复达到输出 token 上限；正在继续（第 {n}/{max} 次）…",
    ),
    "notice.tool_loop": (
        "the model kept repeating the same {name} call {n} times; stopping to avoid a loop",
        "模型连续 {n} 次重复调用同一工具 {name}；为避免死循环已停止",
    ),
    "notice.tool_loop_nudge": (
        "the model repeated the same {name} call {n} times; asking it to try another approach",
        "模型连续 {n} 次重复调用同一工具 {name}；已提示它换一种做法",
    ),
    "notice.tool_cycle": (
        "the model kept repeating a sequence of tool calls; stopping to avoid a loop",
        "模型反复执行同一组工具调用序列；为避免死循环已停止",
    ),
    "notice.tool_cycle_nudge": (
        "the model repeated a sequence of tool calls; asking it to try another approach",
        "模型反复执行同一组工具调用序列；已提示它换一种做法",
    ),
    "notice.tool_markup": (
        "the model emitted raw tool-call markup; the server's tool-call parser is misconfigured",
        "模型输出了未解析的原始工具调用标记；服务端 tool-call parser 配置不正确",
    ),
    "notice.tool_markup_recovered": (
        "the model emitted raw tool-call markup; recovered {n} tool call(s) from it",
        "模型输出了未解析的原始工具调用标记；已从中恢复 {n} 个工具调用",
    ),
    "notice.text_loop": (
        "the model reply is repeating itself; stopping to avoid a loop",
        "模型回复出现重复循环；为避免死循环已停止",
    ),
    # -- console renderer -------------------------------------------------
    "console.thinking": ("thinking", "思考中"),
    "console.error": ("error: {message}", "错误：{message}"),
    "console.aborted": ("aborted", "已中止"),
    "console.tokens": (
        "tokens: in={input} out={output}",
        "tokens：输入={input} 输出={output}",
    ),
    "console.turn_limit": (
        "stopped at the turn limit (--max-turns); send another message to continue",
        "已达到回合上限（--max-turns）；再发一条消息即可继续",
    ),
    "console.empty_reply": (
        "the model returned no reply text; send another message to continue",
        "模型没有返回正文；再发一条消息即可继续",
    ),
    "console.length_limit": (
        "the reply hit the output token limit; send another message to continue",
        "回复达到输出 token 上限；再发一条消息即可继续",
    ),
    "console.tool_loop": (
        "stopped: the model kept repeating itself; send a more specific instruction",
        "已停止：模型陷入重复循环；请发送更明确的指令",
    ),
    "console.tool_markup": (
        "stopped: raw tool-call markup leaked into the reply; check the server's --tool-call-parser",
        "已停止：回复中出现了未解析的原始工具调用标记；请检查服务端的 --tool-call-parser",
    ),
    "prompt.language": (
        "Reply in the user's language.",
        "使用用户的语言回复；若用户使用中文，请用简体中文回复。",
    ),
    # -- TUI --------------------------------------------------------------
    "tui.placeholder": (
        "Ask TM to do something, then Enter. Shift+Enter for a new line.",
        "输入你的需求，回车发送；Shift+Enter 换行。",
    ),
    "tui.working": ("Working", "工作中"),
    "tui.waiting": (
        "waiting for the model {secs}s",
        "等待模型响应 {secs} 秒",
    ),
    "tui.waiting_slow": (
        "no response from the model for {secs}s (Esc to cancel)",
        "模型 {secs} 秒未响应（Esc 取消）",
    ),
    "tui.thinking": (
        "▸ thinking ({chars} chars) — ctrl+o to expand",
        "▸ 思考（{chars} 字）— ctrl+o 展开",
    ),
    "tui.paused": ("Paused  Ctrl+P to resume", "已暂停  Ctrl+P 继续"),
    "tui.stop_hint": ("  Esc/Ctrl+C stop  ·  Ctrl+P pause", "  Esc/Ctrl+C 停止  ·  Ctrl+P 暂停"),
    "tui.stopped": ("Stopped by user.", "已被用户停止。"),
    "tui.history_truncated": (
        "… {count} earlier messages hidden (history is capped to stay responsive)",
        "… 已隐藏更早的 {count} 条消息（为保持流畅限制了历史条数）",
    ),
    "tui.max_turns": (
        "Stopped after {n} turns (raise it with --max-turns). Send another message to continue.",
        "已达到 {n} 回合上限（可用 --max-turns 提高）。再发一条消息即可继续。",
    ),
    "tui.empty_reply": (
        "The model returned no reply text. Send another message to continue.",
        "模型没有返回正文。再发一条消息即可继续。",
    ),
    "tui.length_limit": (
        "The reply hit the output token limit. Send another message to continue.",
        "回复达到输出 token 上限。再发一条消息即可继续。",
    ),
    "tui.tool_loop": (
        "Stopped: the model kept repeating itself. Send a more specific instruction.",
        "已停止：模型陷入重复循环。请发送更明确的指令。",
    ),
    "tui.tool_markup": (
        "Stopped: raw tool-call markup leaked into the reply. Check the server's --tool-call-parser.",
        "已停止：回复中出现了未解析的原始工具调用标记。请检查服务端的 --tool-call-parser。",
    ),
    "tui.queued": (
        "Agent is still working; message queued for the next turn.",
        "Agent 正在运行；消息已排队，将在下一回合发送。",
    ),
    "tui.busy_command": (
        "Agent is still working; press Esc to stop before running a command.",
        "Agent 正在运行；请先按 Esc 停止再执行命令。",
    ),
    "tui.perm_title": ("Permission required", "需要授权"),
    "tui.perm_allow": ("Allow", "允许"),
    "tui.perm_always": ("Always allow", "总是允许"),
    "tui.perm_deny": ("Deny", "拒绝"),
    "tui.perm_hint": (
        "Enter: selected button  ·  Tab: next  ·  Esc: deny",
        "Enter：当前按钮  ·  Tab：切换  ·  Esc：拒绝",
    ),
    "tui.resume_title": ("Resume session", "恢复会话"),
    "tui.copy_selection": ("copied {label}", "已复制{label}"),
    "tui.copy_selection_osc52": (
        "system clipboard unavailable; sent {label} via OSC52 (terminal support required)",
        "系统剪贴板不可用，已通过 OSC52 发送{label}（需要终端支持）",
    ),
    "tui.nothing_to_copy": ("nothing to copy", "没有可复制的内容"),
    "tui.selection": ("selection", "所选内容"),
    "tui.last_reply": ("last reply", "最后一条回复"),
    "tui.stopping": ("stopping...", "正在停止…"),
    "tui.paused_notice": ("paused", "已暂停"),
    "tui.resumed_notice": ("resumed", "已恢复"),
    "tui.auto_on": ("auto-approve on", "自动放行已开启"),
    "tui.auto_off": ("auto-approve off", "自动放行已关闭"),
    "tui.settings_title": ("Settings", "设置"),
    "tui.settings_hint": ("{name} ({kind}): {description}", "{name}（{kind}）：{description}"),
    "tui.settings_choices": ("choices: {choices}", "可选值：{choices}"),
    "tui.settings_value": ("current: {value}", "当前：{value}"),
    "tui.settings_save": ("Save", "保存"),
    "tui.settings_cancel": ("Cancel", "取消"),
    "settings.auto_compact": (
        "compact older context automatically",
        "自动压缩较早的上下文",
    ),
    "settings.compact_threshold": (
        "fraction of the context window that triggers compaction",
        "触发压缩的上下文窗口比例",
    ),
    "settings.compact_keep_recent": (
        "recent messages kept verbatim after compaction",
        "压缩后原样保留的最近消息数",
    ),
    "settings.compact_keep_tokens": (
        "recent tokens kept verbatim after compaction (0 = message count)",
        "压缩后原样保留的最近 token 数（0 表示按消息数）",
    ),
    "settings.compact_max_tokens": (
        "absolute token budget for compaction (0 = window ratio only)",
        "压缩触发的绝对 token 预算（0 表示只用窗口比例）",
    ),
    "settings.prune_tool_output": (
        "rewrite old tool output in the prompt",
        "在提示词中改写旧工具输出",
    ),
    "settings.prune_tool_output_keep_turns": (
        "assistant turns whose tool output is kept verbatim",
        "保留原样工具输出的最近 assistant 回合数",
    ),
    "settings.prune_tool_output_min_chars": (
        "only rewrite tool results at least this long",
        "只改写长度达到该值的工具结果",
    ),
    "settings.prune_tool_output_keep_chars": (
        "characters of the original kept in the stub",
        "改写提示中保留的原文尾部字符数",
    ),
    "settings.spill_dir": (
        "where full rewritten output is saved (blank = default)",
        "被改写输出的完整内容保存目录（空 = 默认）",
    ),
    "settings.read_dedupe": (
        "short answer for an unchanged repeated read",
        "重复读取未变化文件时只回提示",
    ),
    "settings.max_turns": ("max agent turns per prompt", "每次提示的最大回合数"),
    "settings.max_retries": (
        "retries for transient network errors",
        "瞬时网络错误的重试次数",
    ),
    "settings.temperature": (
        "sampling temperature (blank = provider default)",
        "采样温度（空 = 使用 provider 默认）",
    ),
    "settings.thinking": (
        "thinking level for reasoning models: auto | off | low | medium | high",
        "思考模型的思考级别：auto | off | low | medium | high",
    ),
    "settings.language": ("UI language: en | zh | auto", "界面语言：en | zh | auto"),
    "settings.env_probe": (
        "add a machine summary to the system prompt",
        "在系统提示词中加入本机摘要",
    ),
    # -- slash commands ---------------------------------------------------
    "cmd.unknown": ("unknown command: /{command} (try /help)", "未知命令：/{command}（可试 /help）"),
    "cmd.lang_set": ("language set to {lang}", "语言已设为 {lang}"),
    "cmd.lang_usage": (
        "usage: /lang en|zh|auto (current: {lang})",
        "用法：/lang en|zh|auto（当前：{lang}）",
    ),
    "cmd.thinking_set": (
        "thinking set to {level} (saved to {path})",
        "思考级别已设为 {level}（已保存到 {path}）",
    ),
    "cmd.thinking_usage": (
        "usage: /thinking auto|off|low|medium|high (current: {level})",
        "用法：/thinking auto|off|low|medium|high（当前：{level}）",
    ),
    "cmd.no_session": ("no session (session persistence disabled)", "无会话（已关闭会话持久化）"),
    "cmd.new_session": ("new session {id}", "新会话 {id}"),
    "cmd.cleared": ("conversation cleared", "对话已清空"),
    "cmd.session_info": (
        "session {id} | {count} messages | {path}",
        "会话 {id} | {count} 条消息 | {path}",
    ),
    "cmd.use_resume": ("use /resume <n> or /resume <id>", "用 /resume <序号> 或 /resume <id>"),
    "cmd.no_sessions": ("no saved sessions", "没有已保存的会话"),
    "cmd.no_match": ("no session matching '{argument}'", "没有匹配 '{argument}' 的会话"),
    "cmd.resume_cancelled": ("resume cancelled", "已取消恢复"),
    "cmd.resumed": ("resumed session {id} ({count} messages)", "已恢复会话 {id}（{count} 条消息）"),
    "cmd.no_points": ("no conversation points yet", "还没有对话节点"),
    "cmd.tree_hint": (
        "use /tree <n> to branch, /fork <n> to fork into a new file",
        "用 /tree <n> 分支，用 /fork <n> 复制为新文件",
    ),
    "cmd.usage_tree": ("usage: /tree <n>", "用法：/tree <n>"),
    "cmd.out_of_range": ("point out of range (1..{count})", "节点超出范围（1..{count}）"),
    "cmd.branched": ("branched at point {index}; {count} messages active", "已从第 {index} 个节点分支；当前 {count} 条消息"),
    "cmd.usage_fork": ("usage: /fork <n>", "用法：/fork <n>"),
    "cmd.nothing_to_fork": ("nothing to fork", "没有可分叉的内容"),
    "cmd.forked": ("forked to session {id} | {path}", "已分叉到会话 {id} | {path}"),
    "cmd.models_header": ("models (/model <id> to switch):", "模型列表（/model <id> 切换）："),
    "cmd.model_set": ("model set to {provider}/{id}", "模型已切换为 {provider}/{id}"),
    "cmd.no_skills": ("no skills found", "未找到技能"),
    "cmd.skills_header": ("skills:", "技能："),
    "cmd.no_skill": ("no such skill: {name}", "没有该技能：{name}"),
    "cmd.no_prompts": ("no prompt templates found", "未找到提示词模板"),
    "cmd.prompts_header": ("prompt templates: {names}", "提示词模板：{names}"),
    "cmd.compacted": ("compacted", "已压缩"),
    "cmd.nothing_compact": ("nothing to compact", "没有可压缩的内容"),
    "cmd.nothing_recover": ("nothing to recover", "没有可恢复的操作"),
    "cmd.recovered": ("recovered {count} interrupted operation(s)", "已恢复 {count} 个中断的操作"),
    "cmd.no_journal": ("no change journal available", "没有可用的变更日志"),
    "cmd.nothing_undo": ("nothing to undo", "没有可撤销的变更"),
    "cmd.auto_off_unavailable": ("auto-approve is not available", "自动放行不可用"),
    "cmd.nothing_copy": ("nothing to copy", "没有可复制的内容"),
    "cmd.copied": ("copied assistant message (-{count}) to the clipboard", "已复制倒数第 {count} 条回复到剪贴板"),
    "cmd.clipboard_failed": (
        "could not access the system clipboard; use --no-mouse and the terminal's native copy instead",
        "无法访问系统剪贴板；可改用 --no-mouse 配合终端原生复制",
    ),
    "cmd.trust_unavailable": ("trust is not available", "信任功能不可用"),
    "cmd.trusted": ("trusted {cwd} (restart to apply)", "已信任 {cwd}（重启后生效）"),
    "cmd.untrusted": ("untrusted {cwd} (restart to apply)", "已取消信任 {cwd}（重启后生效）"),
    "cmd.only_n": ("only {n} assistant message(s)", "只有 {n} 条回复"),
    "cmd.settings_header": ("settings ({path}):", "设置（{path}）："),
    "cmd.settings_hint": (
        "enter n=value (e.g. 4=150000), blank to cancel",
        "输入 序号=值（如 4=150000），空行取消",
    ),
    "cmd.settings_prompt": ("setting> ", "设置> "),
    "cmd.settings_bad_line": ("expected n=value", "格式应为 序号=值"),
    "cmd.settings_invalid": ("invalid {name}: {error}", "{name} 无效：{error}"),
    "cmd.settings_saved": ("saved {count} setting(s) to {path}", "已保存 {count} 项设置到 {path}"),
    "cmd.settings_cancelled": ("settings unchanged", "设置未修改"),
    "cmd.settings_no_editor": (
        "edit the file directly, or run /settings in the TUI",
        "可直接编辑该文件，或在 TUI 中运行 /settings",
    ),
    # -- command specs ----------------------------------------------------
    "spec.help": ("show this help", "显示帮助"),
    "spec.model": ("list models or switch model", "列出模型或切换模型"),
    "spec.new": ("start a new session", "新建会话"),
    "spec.session": ("show current session info", "显示当前会话信息"),
    "spec.resume": ("resume a saved session", "恢复已保存的会话"),
    "spec.tree": ("list conversation points or branch", "列出对话节点或分支"),
    "spec.fork": ("fork the session into a new file", "分叉为新会话文件"),
    "spec.compact": ("summarize older context", "压缩较早的上下文"),
    "spec.recover": ("reconcile interrupted durable operations", "恢复中断的持久化操作"),
    "spec.undo": ("roll back the last change(s)", "回退最近的变更"),
    "spec.copy": ("copy the last reply to the clipboard", "复制最后一条回复到剪贴板"),
    "spec.auto": ("toggle auto-approve for this session", "切换本次会话的自动放行"),
    "spec.lang": ("set the language (en|zh|auto)", "设置语言（en|zh|auto）"),
    "spec.thinking": ("set the thinking level", "设置思考级别"),
    "spec.trust": ("trust or untrust this project", "信任或取消信任本项目"),
    "spec.settings": ("edit settings interactively", "交互修改设置"),
    "spec.skills": ("list available skills", "列出可用技能"),
    "spec.prompts": ("list prompt templates", "列出提示词模板"),
    "spec.exit": ("quit", "退出"),
    "help.text": (
        """commands:
  /help                 show this help
  /model [pattern]      list models or switch model
  /new                  start a new session
  /session              show current session info
  /resume [n|id]        resume a saved session (picker when no argument)
  /tree [n]             list conversation points or branch from point n
  /fork [n]             fork the session (at point n) into a new file
  /compact [note]       summarize older context
  /recover              reconcile interrupted durable operations
  /undo [n]             roll back the last n reversible changes
  /copy [n]             copy the nth-from-last reply to the clipboard
  /auto [on|off]        toggle auto-approve for this session
  /lang [en|zh|auto]    set the language
  /thinking [level]     set the thinking level (auto|off|low|medium|high)
  /trust [off]          trust (or untrust) this project for future sessions
  /settings             edit settings.toml interactively
  /skills               list available skills
  /skill:<name>         load a skill into the conversation
  /prompts              list prompt templates
  /<template> [args]    expand a prompt template
  /exit                 quit""",
        """命令：
  /help                 显示本帮助
  /model [pattern]      列出模型或切换模型
  /new                  新建会话
  /session              显示当前会话信息
  /resume [n|id]        恢复已保存会话（不带参数弹出选择器）
  /tree [n]             列出对话节点，或从第 n 个节点分支
  /fork [n]             将会话（第 n 个节点）分叉为新文件
  /compact [note]       压缩较早的上下文
  /recover              恢复被中断的持久化操作
  /undo [n]             回退最近 n 个可逆变更
  /copy [n]             复制倒数第 n 条回复到剪贴板
  /auto [on|off]        切换本次会话的自动放行
  /lang [en|zh|auto]    设置语言
  /thinking [级别]      设置思考级别（auto|off|low|medium|high）
  /trust [off]          信任（或取消信任）本项目，供后续会话使用
  /settings             交互修改 settings.toml
  /skills               列出可用技能
  /skill:<name>         将技能载入对话
  /prompts              列出提示词模板
  /<template> [args]    展开提示词模板
  /exit                 退出""",
    ),
    # -- CLI --------------------------------------------------------------
    "cli.trust_prompt": (
        "{cwd} has project-local resources that can run code or change permissions:",
        "{cwd} 含可执行代码或修改权限的项目本地资源：",
    ),
    "cli.trust_ask": ("Load them? [y]es / [n]o / [a]lways: ", "是否加载？[y]是 / [n]否 / [a]总是："),
    "cli.untrusted_note": (
        "project-local extensions/skills/prompts/policy ignored (untrusted); use --approve or /trust",
        "已忽略项目本地 extensions/skills/prompts/policy（未信任）；可用 --approve 或 /trust",
    ),
    "cli.resuming": ("resuming session {id}", "正在恢复会话 {id}"),
    "cli.tui_fallback": (
        "TUI unavailable: {reason}; using the plain console.",
        "TUI 不可用：{reason}；改用纯控制台。",
    ),
    "cli.tui_fallback_hint": (
        "use --tui to force it, --tui-inline for SSH/Xshell, or --no-tui to choose the console",
        "可用 --tui 强制启用、--tui-inline 适配 SSH/Xshell，或 --no-tui 使用控制台",
    ),
    "cli.aborted": ("aborted", "已中止"),
    "cli.banner_hint": (
        "Esc to stop  ·  / for commands  ·  ! to run a shell command  ·  Ctrl+Shift+Q to quit",
        "Esc 停止  ·  / 命令  ·  ! 执行 shell 命令  ·  Ctrl+Shift+Q 退出",
    ),
    "cli.banner_ask": (
        "Ask TM to explain its features, or type /help.",
        "可让 TM 介绍其功能，或输入 /help。",
    ),
    "cli.build_header": ("build:", "构建："),
    "cli.dirs_header": ("dirs:", "目录："),
    "cli.skills_header": ("skills:", "技能："),
    "cli.extensions_header": ("extensions:", "扩展："),
}


def _normalize(lang: str) -> str:
    value = (lang or "").strip().lower()
    if value in ("zh", "zh-cn", "zh-hans", "cn", "chinese", "中文"):
        return "zh"
    if value in ("en", "en-us", "en-gb", "english"):
        return "en"
    if value == "auto":
        env = os.environ.get("LANG", "") or os.environ.get("LC_ALL", "")
        if env.lower().startswith("zh"):
            return "zh"
        try:
            current = locale.getlocale()[0] or ""
        except (ValueError, TypeError):
            current = ""
        return "zh" if current.lower().startswith("zh") else "en"
    return "en"


def set_language(lang: str) -> str:
    global _LANG
    _LANG = _normalize(lang)
    return _LANG


def get_language() -> str:
    return _LANG


def t(key: str, **kwargs: object) -> str:
    entry = _STRINGS.get(key)
    if entry is None:
        return key
    english, chinese = entry
    text = chinese if _LANG == "zh" else english
    return text.format(**kwargs) if kwargs else text


__all__ = ["LANGUAGES", "get_language", "set_language", "t"]
