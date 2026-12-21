import argparse

from sling import config as config_mod
from sling.agent import SlingAgent
from sling.tool.box import TOOLS
from sling.tool.tag import OUTCOME

EXIT = {
    OUTCOME.COMPLETED: 0,
    OUTCOME.ERROR: 1,
    OUTCOME.EXHAUSTED: 3,
    OUTCOME.TIMEOUT: 4,
    OUTCOME.INTERRUPTED: 130
}

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--task', default = None, help = 'the todo task')
    parser.add_argument('--telemetry-out', default = None, help = 'the json path')
    parser.add_argument('--model', default = None,
                        help = 'override SLING_MODEL for this run, e.g. GLM-5.3-Flash')
    parser.add_argument('--provider', default = None, choices = ['openai', 'deepseek'],
                        help = 'override SLING_PROVIDER for this run')
    parser.add_argument('--ui', default = None, choices = ['en', 'zh'],
                        help = 'interface language for prompts (default: en, or SLING_UI)')
    parser.add_argument('--no-color', action = 'store_true',
                        help = 'disable ANSI colors (also: NO_COLOR / SLING_NO_COLOR env)')
    parser.add_argument('--color', action = 'store_true',
                        help = 'force ANSI colors even when piped (also: FORCE_COLOR env)')
    arg = parser.parse_args()

    cfg = config_mod.CONFIG
    if arg.model or arg.provider or arg.ui or arg.no_color or arg.color:
        cfg = config_mod.rebind_config(cli_model = arg.model, cli_provider = arg.provider)
    if arg.ui:
        object.__setattr__(cfg, 'ui', arg.ui)
    if arg.no_color:
        object.__setattr__(cfg, 'color', False)
    if arg.color:
        object.__setattr__(cfg, 'color', True)

    agent = SlingAgent(TOOLS, cfg = cfg)
    from sling.config import C as _C
    print(_C.dim(f'[sling]: profile = {cfg.profile}, model = {cfg.model_main}, work_space = {cfg.work_space}, guard = {cfg.guard_read}/{cfg.guard_write}, turns = {cfg.max_turns_main}, wall = {cfg.wall_budget}'))
    if not arg.task:
        agent.run(cfg = cfg)
        return

    result = agent.run_task(arg.task, cfg = cfg)
    agent.dump_run(result, arg.task, arg.telemetry_out, cfg = cfg)
    raise SystemExit(EXIT.get(result.outcome, 1))


if __name__ == '__main__':
    main()
