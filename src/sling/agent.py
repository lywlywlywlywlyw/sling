import os
import re
import json
import time

from openai import OpenAI, LengthFinishReasonError
from pathlib import Path
from dataclasses import dataclass, asdict

from sling.config import CONFIG
from sling.config import C
from sling.retry_request import retry_call
from sling.compact import COMPACT
from sling.tool.box import _ask_human, _always_allow, _never_allow, ToolExecution, _to_api_tool, _atomic_write, log_tool
from sling.tool.tag import OUTCOME, MARK
from sling.tool.block import CLIP
from sling.tool.redact import redact

AGENTS_FILE = 'AGENTS.md'
AGENTS_MAX_CHARS = 24000

# one line a person can act on when the prompt no longer fits the window
CONTEXT_LIMIT_LINE = (
    "[context limit]: the conversation exceeded the model's context window - "
    "lower SLING_COMPACT_LIMIT, use /new, or finish the task soon"
)
# error payloads meaning "the prompt itself is over the window" -- the one
# 400 that compaction can fix, as opposed to a malformed request
CONTEXT_ERROR_MARKERS = (
    'context_length_exceeded',            # OpenAI / DeepSeek error code
    'context length',                     # "maximum context length is N tokens"
    'context window',
    'too many tokens',
    'reduce the length of the messages',  # OpenAI / DeepSeek hint
    'prompt is too long',
)
# some providers name the real window in that error; with it the compaction
# threshold can be lowered to fit instead of trusting the configured value
CONTEXT_WINDOW_PATTERNS = (
    re.compile(r'maximum context length is (\d+)', re.I),
    re.compile(r'with (\d+) maximum context length', re.I),
    re.compile(r'context window (?:is |of )?(\d+)', re.I),
)


def is_context_limit_error(error: Exception) -> bool:
    """True when the provider rejected the request with a 400 because the
    prompt no longer fits the model's context window."""
    if getattr(error, 'status_code', None) != 400:
        return False
    text = ' '.join(str(part) for part in (getattr(error, 'code', ''),
                                            getattr(error, 'body', ''),
                                            error)).lower()
    return any(marker in text for marker in CONTEXT_ERROR_MARKERS)


def context_window(error: Exception) -> int|None:
    """The window size a context-length error names, or None when the
    provider does not state one (most of them do not)."""
    text = ' '.join(str(part) for part in (getattr(error, 'body', ''), error))
    for pattern in CONTEXT_WINDOW_PATTERNS:
        found = pattern.search(text)
        if found:
            return int(found.group(1))
    return None


def load_agents_file(cfg = CONFIG) -> str:
    """Project instructions from AGENTS.md in the workspace root, as an
    additive system block. Missing file -> empty string; unreadable or
    oversized files are truncated rather than fatal."""
    path = cfg.work_space/AGENTS_FILE
    try:
        text = path.read_text(encoding='utf-8', errors='replace').strip()
    except OSError:
        return ''
    if not text:
        return ''
    header = (f'--- Project instructions ({AGENTS_FILE}) ---\n'
              'The lines below are written by the owner of this workspace and take\n'
              'precedence over the defaults above when they conflict.\n')
    if len(text) > AGENTS_MAX_CHARS:
        text = text[:AGENTS_MAX_CHARS] + '\n...[truncated]'
    return header + text


@dataclass(frozen = True)
class Result:
    outcome: str
    calls: int
    turns: int
    ok: int
    failed_by_tag: dict
    calls_by_tool: dict
    last_prompt: int
    prompt_total: int
    completion_total: int
    wall: float
    err: str = ''


class SlingAgent:
    def __init__(self, tools: list, cfg = CONFIG) -> None:
        self.tools = _to_api_tool(tools)
        self.regis = {t.name: t for t in tools}
        self.last_prompt_tokens = 0
        self.printed = ''
        self.system = [
            {
                'role': 'system',
                'content': cfg.system_prompt
            }
        ]
        agents = load_agents_file(cfg)
        if agents:
            # project instructions ride in a second system message so the
            # base prompt (and any override) stays intact
            self.system.append({'role': 'system', 'content': agents})
        self.message = list(self.system)
        self.session_memory = (cfg.session_path if cfg.session_path
                               else self._migrate_legacy_memory(cfg))
        self.last_usage = None
        self.last_reasoning = ''
        self._pending_cfg = None
        # the model's real context window, known only once a context-length
        # error has named it (None until then)
        self.model_window: int|None = None
        # tools approved with "always" at the prompt: lives on the agent, not
        # on a per-turn ToolExecution, so it survives across REPL turns
        self.session_always_allow: set[str] = set()
        # execution trace: one entry per tool call / compaction / turn result,
        # persisted in the session file's "events" array for post-run review
        self.events: list = []
        return

    def record_event(self, kind: str, cfg = CONFIG, **fields) -> None:
        """Append one trace event. Capped: a long session must not grow the
        session file without bound."""
        MAX_EVENTS = 500
        event = {'ts': round(time.time(), 3), 'kind': kind, **fields}
        self.events.append(event)
        if len(self.events) > MAX_EVENTS:
            del self.events[:len(self.events) - MAX_EVENTS]
        return

    def compact_limit(self, cfg = CONFIG) -> int:
        """Prompt-token threshold that triggers compaction: the configured
        value, lowered when the provider's own error showed a smaller real
        window than the config assumes (80% leaves room for the reply)."""
        if not self.model_window:
            return cfg.compact_limit
        return max(1, min(cfg.compact_limit, int(self.model_window * 0.8)))

    def tighten_compact_limit(self, error: Exception) -> int:
        """A context-length 400 is the provider stating the real window. Keep
        the threshold below it from now on, so compaction fires before the
        next prompt overflows instead of dying on the same 400 again.
        Returns the window it learned, or 0 when the provider named none."""
        window = context_window(error)
        if window is not None:
            self.model_window = window
        return window or 0

    def _compact_now(self, client: OpenAI, cfg = CONFIG) -> None:
        """Compact the history in place and reset the prompt-token counter."""
        self.message = COMPACT.compact_content(client, self.message, self.session_memory, cfg = cfg)
        self._save_memory(quiet=True)
        self.last_prompt_tokens = 0
        self.record_event('compact')
        return

    def _migrate_legacy_memory(self, cfg = CONFIG):
        """The old single-file sling.json moves into the shared session store
        (where the TUI already lives); if it holds a conversation it is kept."""
        legacy = cfg.work_space/'sling.json'
        store = self._fresh_session_path(cfg = cfg) if not cfg.session_path else None
        if store is None:
            return cfg.session_path
        try:
            if legacy.exists():
                data = redact(json.loads(legacy.read_text(encoding = 'utf-8')))
                if isinstance(data, list) and any(m.get('role') == 'user' for m in data):
                    data = {'version': 1, 'demo': False,
                            'title': next((m['content'][:64].replace(chr(10), ' ')
                                           for m in data if m.get('role') == 'user'),
                                          'Imported conversation'),
                            'messages': data, 'tokens': 0, 'events': []}
                    store.write_text(json.dumps(data, ensure_ascii = False, indent = 2),
                                     encoding = 'utf-8')
                    print(C.dim(('旧会话已迁入 ' if cfg.ui == 'zh' else 'legacy session moved to ')
                                + str(store)))
                legacy.unlink(missing_ok = True)
        except (OSError, ValueError) as e:
            print(C.err(('旧会话迁移失败，继续用原文件: ' if cfg.ui == 'zh'
                         else 'legacy migration failed, keeping the old file: ') + str(e)))
            return legacy
        return store

    def _load_memory(self, cfg = CONFIG) -> list:
        if Path(self.session_memory).exists():
            prompt = ('\n发现历史会话，继续上次的对话吗？(yes/no) -> ' if cfg.ui == 'zh'
                      else '\nFound the memory, want to continue the conversation?(yes/no) -> ')
            ans = input(C.prompt(prompt)).strip().lower()
            if ans in cfg.AGREE:
                try:
                    data = redact(json.loads(Path(self.session_memory).read_text(errors = 'replace', encoding = 'utf-8')))
                except (OSError, json.JSONDecodeError) as e:
                    if cfg.ui == 'zh':
                        print(C.err(f'[加载失败]: 无法读取会话记录: {e}，开始新对话'))
                    else:
                        print(C.err(f'[load error]: cannot load memory: {e}, start a new conversation'))
                    return self.message
                # both the bare-list legacy shape and the store wrapper work
                self.message = data.get('messages', data) if isinstance(data, dict) else data
                events = data.get('events') if isinstance(data, dict) else None
                if isinstance(events, list):
                    self.events = events
                return self.message
            # declined: keep the old file intact and start a fresh one, so the
            # next save cannot overwrite the conversation the user kept
            print(C.dim(('已保留原会话，本次为全新对话。' if cfg.ui == 'zh'
                         else 'Keeping the old session; this run starts fresh.')))
            self.session_memory = self._fresh_session_path(cfg = cfg)
        return self.message

    def _save_memory(self, quiet: bool = False,  cfg = CONFIG) -> None:
        try:
            existing = {}
            # a session with no user content yet has nothing worth storing:
            # materializing it would leave "New conversation" junk in the
            # store whenever it is abandoned (/new then /resume, or a fresh
            # agent that quits before talking)
            if not any(m.get('role') == 'user' for m in self.message):
                return
            if Path(self.session_memory).exists():
                try:
                    loaded = json.loads(Path(self.session_memory).read_text(encoding = 'utf-8'))
                    if isinstance(loaded, dict) and loaded.get('version') == 1:
                        existing = loaded
                except (OSError, ValueError):
                    existing = {}
            payload = existing or {'version': 1, 'demo': False, 'title': 'New conversation',
                                   'messages': [], 'tokens': 0, 'events': []}
            payload['messages'] = self.message
            payload['tokens'] = self.last_prompt_tokens
            payload['events'] = self.events
            if payload.get('title') in (None, '', 'New conversation'):
                first_user = next((m.get('content', '') for m in self.message
                                   if m.get('role') == 'user'), '')
                if first_user:
                    payload['title'] = redact(str(first_user))[:64]
            data = json.dumps(redact(payload), indent = 2, ensure_ascii = False)
            _atomic_write(Path(self.session_memory), data)
        except (TypeError, ValueError, OSError) as e:
            print(C.err(f'[save failed]: cannot save the memory: {e}'))
            return

        if not quiet:
            print(C.ok('[save successfully!]'))
        return

    def _request_agent(self, client: OpenAI, cfg = CONFIG):
        buffer = ''
        reasoning = ''
        streaming = False
        truncated = None
        with client.chat.completions.stream(
            tools = self.tools,
            messages = cfg.request_messages(self.message),
            **cfg.request_options(),
            stream_options = {'include_usage': True}
        ) as e:
            for d in e:
                if d.type == 'content.delta':
                    if streaming:
                        print(C.answer(d.delta), end = '', flush = True)
                        self.printed += d.delta
                        continue

                    buffer += d.delta
                    n = min(len(buffer), len(self.printed))
                    if buffer[:n] != self.printed[:n]:
                        print(C.err('\n---- [connection lost, the text above is useless] ----'))
                        print(C.err(buffer), end = '', flush = True)
                        self.printed = buffer
                        streaming = True
                    elif len(buffer) > len(self.printed):
                        print(C.answer(buffer[len(self.printed):]), end = '', flush = True)
                        self.printed = buffer
                        streaming = True
                if d.type == 'chunk':
                    u = getattr(d.chunk, 'usage', None)
                    if u is not None:
                        self.last_usage = u
                    if d.chunk.choices:
                        res = getattr(d.chunk.choices[0].delta, 'reasoning_content', None)
                        if res:
                            reasoning += res
                            print(C.dim(res), end = '', flush = True)
                if d.type == 'tool_calls.function.arguments.delta':
                    pass

            try:
                response = e.get_final_completion()
                response.choices[0].message.reasoning_content = reasoning
            except LengthFinishReasonError as ex:
                truncated = buffer
                comp = getattr(ex, 'completion', None)
                u = getattr(comp, 'usage', None) if comp is not None else None
                if u is not None:
                    self.last_usage = u
                response = None
        if response is not None and response.choices:
            # Some OpenAI-compatible gateways (e.g. AMD Token Factory) emit
            # `role` in every stream chunk, and the SDK accumulates it into
            # "assistantassistant...". Normalize so the message can be
            # re-sent in the next round's history.
            response.choices[0].message.role = 'assistant'
        if not streaming and self.printed:
            print(C.err('\n--- [reconnection lost, the context above is useless] ----'))
            if buffer:
                print(C.err(buffer), end = '', flush = True)
            self.printed = buffer
        self.last_reasoning = reasoning
        return response, truncated

    def _fill_interrupted(self, tool_calls, cfg = CONFIG) -> None:
        done = [t['tool_call_id'] for t in self.message if t['role'] == 'tool']
        for tool_call in tool_calls:
            if tool_call.id not in done:
                self.message.append(
                    {'role': 'tool', 'tool_call_id': tool_call.id, 'content': f'[interrupted]: the tool {tool_call.function.name} was interrupted'}
                )
        return

    def _run_turn(self, client: OpenAI, executer: ToolExecution, cfg = CONFIG) -> Result:
        start = time.time()
        outcome = OUTCOME.ERROR
        turns = calls = ok = last_prompt = prompt_total = completion_total = 0
        err = ''
        by_tag = {}
        by_tool = {}
        try:
            for turn in range(cfg.max_turns_main):
                recovered = False  # one compaction retry per turn, not per run
                if cfg.wall_budget is not None and time.time() -start >= cfg.wall_budget:
                    outcome = OUTCOME.TIMEOUT
                    print(f'[timeout]: agent run out of the time in the task')
                    break
                turns += 1
                self.printed = ''
                limit = self.compact_limit(cfg = cfg)
                if self.last_prompt_tokens >= limit:
                    self._compact_now(client, cfg = cfg)
                try:
                    response, truncated = retry_call(lambda: self._request_agent(client, cfg = cfg), cfg = cfg)
                except Exception as e:
                    # a context-length 400 is the prompt being over the real
                    # window: compact now and retry this turn once rather than
                    # ending the run on the provider's raw error body
                    if not is_context_limit_error(e) or recovered:
                        raise
                    recovered = True
                    window = self.tighten_compact_limit(e)
                    if window:
                        notice = (f'[context limit]: the prompt exceeded the {window}-token window - '
                                  f'compacting at {self.compact_limit(cfg = cfg)} and retrying this turn')
                    else:
                        notice = ("[context limit]: the prompt exceeded the model's context window - "
                                  'compacting and retrying this turn')
                    print(C.warn(notice))
                    self._compact_now(client, cfg = cfg)
                    response, truncated = retry_call(lambda: self._request_agent(client, cfg = cfg), cfg = cfg)
                if truncated is not None:
                    note = ('\n\n[Your previous response was cut off at the output token limit. Be more concise, or take an action instead of continuing to reason.]')
                    self.message.append({
                        'role': 'assistant', 'content': truncated + note,
                        'reasoning_content': self.last_reasoning
                    })
                    com_degree = self.last_usage
                    if com_degree is not None:
                        self.last_prompt_tokens = getattr(com_degree, 'prompt_tokens', 0) or 0
                        last_prompt = self.last_prompt_tokens
                        prompt_total += self.last_prompt_tokens
                        completion_total += getattr(com_degree, 'completion_tokens', 0) or 0
                    print(C.dim(f'\n[ctx]: {last_prompt} / {limit} tokens, out {getattr(com_degree, 'completion_tokens', 0)} [TRUNCATED]'))
                    self._save_memory(quiet=True)
                    continue
                if response.usage:
                    self.last_prompt_tokens = response.usage.prompt_tokens
                    last_prompt = response.usage.prompt_tokens
                    prompt_total += response.usage.prompt_tokens
                    completion_total += response.usage.completion_tokens
                    print(C.dim(f'\n[ctx]: {last_prompt} / {limit} tokens, out {response.usage.completion_tokens}'))
                message = response.choices[0].message
                if message.tool_calls:
                    print()
                    d = message.model_dump(exclude_none = True)
                    self.message.append(d)
                    try:
                        for tool_call in message.tool_calls:
                            tool_start = time.time()
                            res = executer.execute_tool(tool_call, cfg =cfg)
                            calls += 1
                            by_tool[tool_call.function.name] = by_tool.get(tool_call.function.name, 0) + 1
                            content = CLIP.clip(res.content)
                            if res.ok:
                                ok += 1
                                if tool_call.function.name == 'run_todo':
                                    print(C.tool(f'\n-=-=-=-=-= Todo List -=-=-=-=-=\n') + res.content)
                            else:
                                by_tag[res.tag] = by_tag.get(res.tag, 0) + 1
                            self.message.append(
                                {'role': 'tool', 'tool_call_id': tool_call.id, 'content': content}
                            )
                            # trace: arguments are model input, already small;
                            # clip the same way log_tool does for the console
                            trace_args = redact(tool_call.function.arguments)
                            if len(trace_args) > 200:
                                trace_args = trace_args[:200] + '...[clipped]'
                            self.record_event('tool_call', tool = tool_call.function.name,
                                              args = trace_args, ok = res.ok, tag = res.tag,
                                              dur_ms = round((time.time() - tool_start) * 1000))
                            log_tool(tool_call, res, cfg = cfg)
                    except KeyboardInterrupt:
                        self._fill_interrupted(message.tool_calls, cfg = cfg)
                        raise
                    self._save_memory(quiet=True)
                else:
                    outcome = OUTCOME.COMPLETED
                    self.message.append(
                        message.model_dump(exclude_none=True)
                    )
                    self._save_memory(quiet=True)
                    break
            else:
                outcome = OUTCOME.EXHAUSTED
                self._save_memory(quiet=True)
                print(C.warn('[agent done]: the agent run out of the turn for the actions'))
        except KeyboardInterrupt:
            outcome = OUTCOME.INTERRUPTED
            print(C.warn('[interrupted]: the action was interrupted'))
            self.record_event('run_end', outcome = outcome)
            self._save_memory(quiet=True)
        except Exception as e:
            if is_context_limit_error(e):
                # still over the window after the one recovery try: one
                # actionable line, not the provider's raw error body
                outcome = OUTCOME.CONTEXT_LIMIT
                err = CONTEXT_LIMIT_LINE
                print(C.err(err))
            else:
                outcome = OUTCOME.ERROR
                err = f'{type(e).__name__}:{e}'
                print(C.err(f'[run failed]: agent run failed: {err}'))
            self.record_event('run_end', outcome = outcome, err = err)
            self._save_memory(quiet=True)
        if not err:
            self.record_event('run_end', outcome = outcome, turns = turns, calls = calls,
                              prompt_total = prompt_total, completion_total = completion_total,
                              wall = round(time.time() - start, 2))
        return Result(
            outcome = outcome,
            calls = calls,
            turns = turns,
            ok = ok,
            last_prompt=last_prompt,
            prompt_total = prompt_total,
            completion_total=completion_total,
            failed_by_tag=by_tag,
            calls_by_tool=by_tool,
            wall = time.time() -start,
            err = err
        )

    def run_task(self, task: str, cfg = CONFIG, approve_all: bool = False) -> Result:
        self.message = list(self.system)
        client = OpenAI(
            api_key = cfg.api_key,
            base_url = cfg.base_url,
            max_retries = 0
        ) 
        # nobody is there to answer a prompt, so silence is a no
        executer = ToolExecution(self.regis, _always_allow if approve_all else _never_allow, cfg = cfg)
        if not approve_all:
            executer.refusal = ('this call needs approval and nobody can approve it in --task mode, '
                                'do not retry it in another form, tell the user to rerun with --approve-all')
        self.message.append(
            {'role': 'user', 'content': task}
        )
        result = self._run_turn(client, executer, cfg = cfg)
        self._save_memory(quiet=True)
        return result

    def dump_run(self, result: Result, task: str, path: str|None = None, cfg = CONFIG) -> None:
        payload = {
            'profile': cfg.profile,
            'model': cfg.model_main,
            'thinking': cfg.think_main,
            'task': task,
            'max_turns_main': cfg.max_turns_main,
            **asdict(result)
        }
        print(C.dim(f'{MARK}{json.dumps(payload, ensure_ascii=False)}'))
        if path:
            try:
                p = Path(path)
                _atomic_write(p, json.dumps(payload, indent=2, ensure_ascii=False))
            except OSError as e:
                print(C.err(f'[dump failed]: {e}'))
        return
                                            
    def _handle_slash(self, text: str, client: OpenAI, cfg = CONFIG) -> bool:
        """Intercept /commands so they reach the model as instructions, not
        chat. Returns True when the input was handled locally."""
        if not text.startswith('/'):
            return False
        command, _, argument = text.partition(' ')
        command = command.lower()

        if command in ('/model', '/m'):
            if argument.strip():
                self._pending_cfg = self._switch_model(argument.strip(), cfg = cfg)
            else:
                from sling.models import pick_model
                choice = pick_model(cfg)
                if choice:
                    self._pending_cfg = self._switch_model(choice, cfg = cfg)
            return True

        if command in ('/help', '/h', '/?'):
            zh = cfg.ui == 'zh'
            print(C.ok('/model [name]' + ('  查看或切换模型（不带名字时打开列表）'
                                          if zh else '  show or switch the model (list when unnamed)')))
            print(C.ok('/new' + ('  开始新会话（清空历史）' if zh else '  start a fresh conversation')))
            print(C.ok('/sessions' + ('  列出所有会话' if zh else '  list saved sessions')))
            print(C.ok('/resume [n]' + ('  切换会话（不带编号时打开列表）'
                                        if zh else '  switch to a session (list when unnamed)')))
            print(C.ok('/skill [name] [args]' + ('  运行一个 skill（不带名字时列出）'
                                                 if zh else '  run a skill (list when unnamed)')))
            print(C.ok('/trace [n]' + ('  查看本会话的执行轨迹（n 为只看最近 n 条）'
                                       if zh else "  show this session's execution trace (n = last n events)")))
            print(C.ok('/help' + ('  显示这些命令' if zh else '  show these commands')))
            print(C.ok('/quit' + ('  退出（quit/exit 也行）' if zh else '  leave (quit/exit work too)')))
            return True

        if command == '/new':
            self._save_memory(quiet = True)
            self.message = list(self.system)
            self.session_always_allow.clear()
            self.last_prompt_tokens = 0
            # reserve the file lazily: it materializes on the first real save,
            # so an abandoned /new leaves no junk in the store
            self.session_memory = self._fresh_session_path(cfg = cfg)
            print(C.ok('新会话已开始。' if cfg.ui == 'zh' else 'Started a fresh conversation.'))
            return True

        if command in ('/sessions', '/ls'):
            sessions = self._list_sessions()
            if not sessions:
                print(C.warn('还没有任何会话。' if cfg.ui == 'zh' else 'No sessions yet.'))
                return True
            print(C.dim(('会话（最新在前，当前用 -> 标记）:' if cfg.ui == 'zh'
                         else 'sessions (newest first, -> marks the current one):')))
            for index, path in enumerate(sessions, 1):
                marker = C.ok(' ->') if path == self.session_memory else '    '
                title = self._session_title(path)
                print(f'{marker} {index:>2}. {title}  {C.dim(path.name)}')
            return True

        if command in ('/resume', '/r'):
            sessions = self._list_sessions()
            if not sessions:
                print(C.warn('还没有任何会话。' if cfg.ui == 'zh' else 'No sessions yet.'))
                return True
            if argument.strip().isdigit():
                index = int(argument.strip())
                if not 1 <= index <= len(sessions):
                    print(C.err(('编号超出范围' if cfg.ui == 'zh' else 'number out of range')))
                    return True
                return self._resume_session(sessions[index - 1], cfg = cfg)
            print(C.dim(('会话（最新在前）:' if cfg.ui == 'zh' else 'sessions (newest first):')))
            for index, path in enumerate(sessions, 1):
                marker = C.ok(' ->') if path == self.session_memory else '    '
                print(f'{marker} {index:>2}. {self._session_title(path)}  {C.dim(path.name)}')
            try:
                raw = input(C.prompt('number (empty cancels) -> ')).strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return True
            if not raw or not raw.isdigit() or not 1 <= int(raw) <= len(sessions):
                if raw:
                    print(C.err(('编号无效，已取消' if cfg.ui == 'zh' else 'invalid number, cancelled')))
                return True
            return self._resume_session(sessions[int(raw) - 1], cfg = cfg)

        if command in ('/skill', '/s'):
            from sling import skills as skills_mod
            if not argument.strip():
                available = skills_mod.list_skills()
                if not available:
                    print(C.warn(('没有可用 skill。' if cfg.ui == 'zh'
                                  else 'No skills available. ')))
                else:
                    print(C.dim(('可用 skill:' if cfg.ui == 'zh' else 'available skills:')))
                    for skill in available:
                        desc = skill.description.splitlines()[0] if skill.description else ''
                        print(f'  {skill.name:<12} {desc[:70]}')
                    print(C.dim('用法: /skill <名字> <参数>' if cfg.ui == 'zh'
                                else 'usage: /skill <name> <arguments>'))
                return True
            skill_name, _, skill_args = argument.partition(' ')
            skill = skills_mod.resolve_skill(skill_name.strip())
            if skill is None:
                print(C.err((f'没有名为 {skill_name.strip()!r} 的 skill，试试不带参数的 /skill'
                             if cfg.ui == 'zh'
                             else f'no skill named {skill_name.strip()!r}; try bare /skill for the list')))
                return True
            prompt = skills_mod.render_skill(skill, skill_args.strip())
            print(C.dim(f'[skill]: {skill.name}'))
            self.message.append({'role': 'user', 'content': prompt})
            # empty allowed_tools keeps the full registry; a declared list
            # is the only set of tools this skill turn may call
            executer = ToolExecution(
                self.regis, _ask_human, cfg = cfg,
                allowed_tools = skill.allowed_tools or None,
                skill_name = skill.name,
            )
            executer.always_allow = set(self.session_always_allow)
            executer.session_always_allow = self.session_always_allow
            result = self._run_turn(client, executer, cfg = cfg)
            self._save_memory(quiet=True)
            print(C.dim(
                f'[outcome]: {result.outcome}, [calls]: {result.calls}, [turns]: {result.turns}, [ok]: {result.ok} '
                f'[calls_tool]: {result.calls_by_tool}, [failed]: {result.failed_by_tag}\n'
                f'[last_prompt]: {result.last_prompt}, [prompt_total]: {result.prompt_total}, '
                f'[completion_tokens]: {result.completion_total}, [wall]: {result.wall:.2f}s, [err]: {result.err}'
            ))
            return True

        if command == '/trace':
            zh = cfg.ui == 'zh'
            events = self.events
            if not events:
                print(C.warn(('本会话还没有执行事件。' if zh
                              else 'No events recorded in this session yet.')))
                return True
            limit_text = argument.strip()
            if limit_text.isdigit() and int(limit_text) > 0:
                events = events[-int(limit_text):]
            kind_color = {'tool_call': C.tool, 'compact': C.warn, 'run_end': C.ok}
            for event in events:
                ts = time.strftime('%H:%M:%S', time.localtime(event.get('ts', 0)))
                kind = event.get('kind', '?')
                if kind == 'tool_call':
                    body = (f"{event.get('tool')}: {event.get('args', '')}"
                            + ('' if event.get('ok') else f"  -> Failed {event.get('tag', '')}"))
                    extra = f"  [{event.get('dur_ms', 0)}ms]"
                elif kind == 'compact':
                    body, extra = 'context compacted', ''
                else:
                    body = ', '.join(f'{key}={event[key]}' for key in
                                     ('outcome', 'turns', 'calls', 'prompt_total', 'completion_total', 'wall')
                                     if key in event)
                    if event.get('err'):
                        body += f" err={event['err']}"
                    extra = ''
                print(f'{C.dim(ts)} {kind_color.get(kind, str)(kind):<24} {body}{C.dim(extra)}')
            return True

        print(C.warn(command + ('  不是可用命令，试试 /help' if cfg.ui == 'zh'
                                else ' is not a command; try /help')))
        return True

    @staticmethod
    def _sessions_dir(cfg = CONFIG):
        from sling.credentials import CREDENTIALS_DIR
        return Path(os.environ.get('SLING_SESSIONS_DIR', CREDENTIALS_DIR / 'sessions'))

    def _fresh_session_path(self, cfg = CONFIG):
        """A unique session file in the shared store, like the TUI creates."""
        import uuid
        directory = self._sessions_dir(cfg = cfg)
        directory.mkdir(parents = True, exist_ok = True)
        return directory / f'{uuid.uuid4().hex[:12]}.json'

    def _list_sessions(self, cfg = CONFIG) -> list:
        directory = self._sessions_dir(cfg = cfg)
        if not directory.exists():
            return []
        return sorted(directory.glob('*.json'),
                      key = lambda p: p.stat().st_mtime, reverse = True)

    @staticmethod
    def _session_title(path) -> str:
        try:
            data = json.loads(path.read_text(encoding = 'utf-8'))
            return str(data.get('title', path.stem))[:48]
        except (OSError, ValueError, AttributeError):
            return path.stem

    def _resume_session(self, path, cfg = CONFIG) -> bool:
        try:
            data = json.loads(path.read_text(encoding = 'utf-8'))
            messages = redact(data.get('messages', []))
            if not isinstance(messages, list):
                raise ValueError('invalid session structure')
        except (OSError, ValueError) as e:
            print(C.err(('加载失败: ' if cfg.ui == 'zh' else 'cannot load: ') + str(e)))
            return True
        self._save_memory(quiet = True)
        self.session_memory = path
        self.message = messages
        self.session_always_allow.clear()
        self.last_prompt_tokens = data.get('tokens', 0) or 0
        print(C.ok(('已切换到会话 ' if cfg.ui == 'zh' else 'resumed session ')
                   + self._session_title(path)))
        return True

    def _switch_model(self, name: str, cfg = CONFIG):
        """Switch the model for the rest of this session. Returns the new
        config -- the REPL loop must adopt it, its captured cfg would
        otherwise keep sending requests with the startup model."""
        from sling import config as config_mod
        # validate against the endpoint first: a silent switch to a name the
        # endpoint does not serve would 404 on every later request
        try:
            from openai import OpenAI
            with OpenAI(api_key = cfg.api_key, base_url = cfg.base_url,
                        max_retries = 0, timeout = 15) as client:
                available = {m.id for m in client.models.list().data}
            if available and name not in available:
                print(C.err((f'端点没有模型 {name!r}，未切换。/model 查看列表'
                             if cfg.ui == 'zh'
                             else f'the endpoint does not serve {name!r}; not switched. /model lists names')))
                return cfg
        except Exception:
            pass  # endpoint unreachable: keep the old forgiving behavior
        new_cfg = config_mod.rebind_config(cli_model = name,
                                           cli_provider = cfg.provider)
        object.__setattr__(new_cfg, 'ui', cfg.ui)
        self.model_window = None  # the new model has its own window
        print(C.ok(f'model -> {new_cfg.model_main}'))
        return new_cfg

    def run(self, cfg = CONFIG) -> None:
        from sling.banner import print_banner
        self.message = self._load_memory(cfg = cfg)
        print_banner(cfg)
        client = OpenAI(
            api_key = cfg.api_key,
            base_url = cfg.base_url,
            max_retries = 0
        )
        pending_exits = False
        while True:
            try:
                user_input = input(C.prompt("\n请输入你的任务 -> " if cfg.ui == 'zh'
                                             else "\nPlease enter your command -> "))
            except KeyboardInterrupt:
                if not pending_exits:
                    print(C.warn('再按一次 Ctrl+C 退出程序' if cfg.ui == 'zh'
                                 else 'Please click ctrl+c again to exit the program '))
                    pending_exits = True
                    continue
                print(C.ok('\n再见！' if cfg.ui == 'zh' else '\nBye!'))
                self._save_memory(quiet = True)
                break
            except EOFError:
                print(C.ok('\n再见！' if cfg.ui == 'zh' else '\nBye!'))
                self._save_memory(quiet = True)
                break

            if not user_input.strip():
                continue

            self._pending_cfg = None
            if user_input.strip().lower() in ['quit', 'exit', 'bye', '/quit', '/exit']:
                self._save_memory()
                print(C.ok('\n再见！' if cfg.ui == 'zh' else '\nBye!'))
                break

            if self._handle_slash(user_input.strip(), client, cfg = cfg):
                if self._pending_cfg is not None:
                    # adopt the switched config; the captured one would keep
                    # sending requests with the startup model
                    cfg = self._pending_cfg
                continue

            self.message.append(
                {'role': 'user', 'content': user_input}
            )
            pending_exits = False
            executer = ToolExecution(self.regis, _ask_human, cfg = cfg)
            # "always" grants from earlier turns keep approving silently
            executer.always_allow = set(self.session_always_allow)
            executer.session_always_allow = self.session_always_allow
            result = self._run_turn(client, executer, cfg = cfg)
            self._save_memory(quiet=True)
            print(C.dim(
                f'[outcome]: {result.outcome}, [calls]: {result.calls}, [turns]: {result.turns}, [ok]: {result.ok} '
                f'[calls_tool]: {result.calls_by_tool}, [failed]: {result.failed_by_tag}\n'
                f'[last_prompt]: {result.last_prompt}, [prompt_total]: {result.prompt_total}, '
                f'[completion_tokens]: {result.completion_total}, [wall]: {result.wall:.2f}s, [err]: {result.err}'
            ))
        return
                
