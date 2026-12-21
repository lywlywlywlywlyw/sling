"""CLI welcome banner for the interactive REPL.

A big ANSI-wordmark, a short context line (model, workspace, guard state),
and a tip row -- drawn with plain ANSI so it works without rich and honors
NO_COLOR. The TUI keeps its own richer layout; this is the REPL's front door.
"""
from shutil import get_terminal_size

from sling.config import ANSI, RESET, color_enabled

_WORDMARK = [
    '███████╗██╗     ██╗███╗   ██╗ ██████╗ ',
    '██╔════╝██║     ██║████╗  ██║██╔════╝ ',
    '███████╗██║     ██║██╔██╗ ██║██║  ███╗',
    '╚════██║██║     ██║██║╚██╗██║██║   ██║',
    '███████║███████╗██║██║ ╚████║╚██████╔╝',
    '╚══════╝╚══════╝╚═╝╚═╝  ╚═══╝ ╚═════╝ ',
]

_TIPS_EN = ('Type a task and press Enter  ·  /model switches model  ·  '
            '/help shows all commands  ·  sling-tui for the full UI')
_TIPS_ZH = ('输入任务后回车  ·  /model 切换模型  ·  '
            '/help 查看命令  ·  sling-tui 打开完整界面')


def _dim(text: str, enabled: bool) -> str:
    return f'{ANSI["dim"]}{text}{RESET}' if enabled else text


def print_banner(cfg) -> None:
    """Draw the welcome screen: wordmark, context line, tips."""
    color = color_enabled(cfg)
    cyan, reset = ANSI['cyan'], RESET
    for line in _WORDMARK:
        print(f'{cyan}{line}{reset}' if color else line)
    guards = 'on' if (cfg.guard_read and cfg.guard_write) else 'off'
    columns = get_terminal_size().columns

    if cfg.ui == 'zh':
        context = (f'model {cfg.model_main}  ·  工作区 {cfg.work_space}  ·  '
                   f'守卫 {guards}  ·  轮数上限 {cfg.max_turns_main}')
        tips = _TIPS_ZH
    else:
        context = (f'model {cfg.model_main}  ·  workspace {cfg.work_space}  ·  '
                   f'guard {guards}  ·  max turns {cfg.max_turns_main}')
        tips = _TIPS_EN

    print()
    print(_dim(f'  {context}', color))
    # keep each hint line inside the terminal width; wrap on the separators
    prefix = '  '
    line = prefix
    for part in tips.split('  ·  '):
        piece = part if line == prefix else f'  ·  {part}'
        if len(line) + len(piece) > max(columns - 2, 40) and line != prefix:
            print(_dim(line.rstrip(), color))
            line = prefix + '    '
        line += piece
    print(_dim(line.rstrip(), color))
    print(_dim('  ' + '─' * min(64, max(20, columns - 4)), color))
