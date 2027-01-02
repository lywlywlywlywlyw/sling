import time
import json

from pathlib import Path
from openai import OpenAI

from sling.config import CONFIG
from sling.config import C
from sling.retry_request import retry_call
from sling.tool.redact import redact

class CompactContent:
    def __init__(self) -> None:
        pass

    @staticmethod
    def _system_count(message: list, cfg = CONFIG) -> int:
        """Leading system messages -- the base prompt and, when present, the
        AGENTS.md project instructions -- are not conversation history: they
        stay as they are across compaction."""
        count = 0
        while count < len(message) and message[count].get('role') == 'system':
            count += 1
        return max(count, 1)

    def _get_cut(self, message: list, cfg = CONFIG) -> int:
        cut = len(message) - cfg.recent_keep
        keep = self._system_count(message, cfg = cfg)
        while cut > keep and message[cut]['role'] == 'tool':
            cut -= 1
        return cut

    def _get_user(self, old: list, cfg = CONFIG) -> str:
        hits = []
        for item in old:
            role = item.get('role')
            if role == 'user':
                hits.append(f'[user]: {item.get("content")}')
            if role == 'assistant':
                if item.get("content"):
                    hits.append(f'[assistant]: {item.get("content")}')
                if item.get("tool_calls"):
                    for tc in item.get("tool_calls"):
                        fun = tc['function']['name']
                        args = tc['function']['arguments']
                        hits.append(f'[tool call]: {fun}: {args[:200]}')
            if role == 'tool':
                hits.append(f'[tool result]: {str(item.get("content"))[:200]}')
        hits_con = '\n'.join(hits)
        # six-section structured handoff (borrowed from KamaClaude's compactor):
        # another instance continues this task from the summary alone, so the
        # sections decide whether it can pick the work up seamlessly
        return f"""
You are compressing an agent conversation into a handoff summary.
Another LLM instance will continue this task from your summary alone — make it complete.

Structure your response with exactly these six sections:

## 1. Original Goal
One sentence describing what the user asked the agent to accomplish.

## 2. Completed Steps
Bullet list of what has been done. Be specific (file paths, commands run, decisions made).

## 3. Key Constraints & Discoveries
Facts learned during the run that affect future decisions (e.g., API limitations,
file formats, user preferences stated mid-conversation).

## 4. Current File State
For each file that was created or modified: path, a one-line description of its current state.

## 5. Remaining TODOs
Ordered list of what still needs to be done to complete the original goal.

## 6. Critical Data
Any values the next LLM needs verbatim: IDs, tokens, exact error messages, config
values discovered during the run.

Be concise. Omit reasoning steps and intermediate attempts. Keep conclusions.

--- Conversation history to compress ---

{hits_con}
"""

    def _request_agent(self, client: OpenAI, user_prompt: str, cfg = CONFIG) -> str|None:
        response = client.chat.completions.create(
            **cfg.request_options(sub=True),
            messages = [
                {
                    'role': 'system',
                    'content': 'you are a summarizing agent whose responsibility is to summarize the history conversation by giving the summary report'
                },
                {
                    'role': 'user',
                    'content': user_prompt
                }
            ],
            stream = False
        )
        return response.choices[0].message.content

    def _compact_text(self, cut: int, response: str, message: list, cfg = CONFIG) -> list:
        return [
            *message[:self._system_count(message, cfg = cfg)],
            {'role': 'assistant', 'content': f'Here is the summary of the history conversation: {response}', 'reasoning_content': ''},
            *message[cut:]
        ]

    def compact_content(self, client: OpenAI, message: list, session_path: str|Path|None = None,  cfg = CONFIG) -> list:
        cut = self._get_cut(message, cfg = cfg)
        keep = self._system_count(message, cfg = cfg)
        if cut <= keep:
            return message
        old = redact(message[keep:cut])
        user_prompt = self._get_user(old, cfg = cfg)
        start = time.time()
        print(C.warn('[compact content]: compacting the content....'))
        try:
            response = retry_call(lambda: self._request_agent(client, user_prompt, cfg = cfg), cfg = cfg)
            if session_path is not None:
                try:
                    hist = Path(session_path).with_name('sling_history.jsonl')
                    with open(hist, 'a', encoding = 'utf-8') as f:
                        f.write(json.dumps({'ts': time.time(), 'removed': old}, ensure_ascii=False) + '\n')
                except Exception as e:
                    print(C.err(f'[compact content]: history dump failed: {type(e).__name__}: {e}'))
            message_new = self._compact_text(cut, redact(response), message, cfg = cfg)
        except Exception as e:
            print(C.err(f'[compact content]: compact failed: {type(e).__name__}: {e}, skip this round'))
            # the context is over the limit and compaction did not happen:
            # tell the model, or it keeps producing long turns on a full window
            message = list(message)
            message.append({'role': 'user', 'content': (
                '[compact failed]: the conversation is over the context limit and '
                'compaction failed this round. Keep the next responses short, avoid '
                're-reading large files, and finish the current task soon. The next '
                'attempt to compact happens automatically.' if cfg.ui == 'zh' else
                '[compact failed]: 会话已超出上下文上限且本轮压缩失败。接下来的回复请简短，'
                '避免重读大文件，尽快收尾当前任务。下一轮会自动重试压缩。')})
            return message
        end = time.time() -start
        print(C.ok(f'[compact content]: compact done -- {end:.1f}s'))
        return message_new


COMPACT = CompactContent()
            
            
