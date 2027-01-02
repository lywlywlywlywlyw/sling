import argparse
from importlib.metadata import version

EXIT = {
    'completed': 0,
    'error': 1,
    'exhausted': 3,
    'timeout': 4,
    'context_limit': 5,
    'interrupted': 130
}


def run_account_command(args) -> int:
    """login/logout/status must work without a configured key, so they run
    before sling.config is imported (it raises at import time without one)."""
    from sling import credentials
    if args.command == 'login':
        return credentials.login_cmd(args)
    if args.command == 'logout':
        return credentials.logout_cmd()
    return credentials.status_cmd()


def run_agent(args) -> None:
    from sling.credentials import apply_credentials
    apply_credentials()

    from sling.agent import SlingAgent
    from sling import config as config_mod
    from sling.tool.box import TOOLS
    from sling.tool.tag import OUTCOME

    cfg = config_mod.CONFIG
    if args.model or args.provider or args.ui or args.no_color or args.color:
        cfg = config_mod.rebind_config(cli_model = args.model, cli_provider = args.provider)
    if args.ui:
        object.__setattr__(cfg, 'ui', args.ui)
    if args.no_color:
        object.__setattr__(cfg, 'color', False)
    if args.color:
        object.__setattr__(cfg, 'color', True)

    agent = SlingAgent(TOOLS, cfg = cfg)
    if not args.task:
        # the REPL draws its own welcome banner; the one-liner stays for
        # --task so telemetry consumers keep a stable first line
        agent.run(cfg = cfg)
        return
    from sling.config import C as _C
    print(_C.dim(f'[sling]: profile = {cfg.profile}, model = {cfg.model_main}, work_space = {cfg.work_space}, guard = {cfg.guard_read}/{cfg.guard_write}, turns = {cfg.max_turns_main}, wall = {cfg.wall_budget}'))

    if args.approve_all:
        print(_C.warn('[--approve-all]: run_bash, run_sandbox and run_subagent run without asking'))

    result = agent.run_task(args.task, cfg = cfg, approve_all = args.approve_all)
    agent.dump_run(result, args.task, args.telemetry_out, cfg = cfg)
    raise SystemExit(EXIT.get(result.outcome, 1))


def main() -> None:
    parser = argparse.ArgumentParser(prog = 'sling',
        description = 'a small coding agent. Without a subcommand this starts the agent.')
    parser.add_argument(
        '--version',
        action='version',
        version=f"%(prog)s {version('sling')}",
    )
    sub = parser.add_subparsers(dest = 'command')

    login = sub.add_parser('login', help = 'store API settings in ~/.sling/credentials.json')
    login.add_argument('--key', default = None, help = 'API key (omit to enter it hidden)')
    login.add_argument('--base-url', dest = 'base_url', default = None, help = 'OpenAI-compatible endpoint')
    login.add_argument('--model', default = None, help = 'main model name')
    login.add_argument('--sub-model', dest = 'sub_model', default = None, help = 'sub-agent model name')
    login.add_argument('--provider', default = None, help = 'deepseek or openai')
    login.add_argument('--reasoning-effort', dest = 'reasoning_effort', default = None, help = 'openai reasoning effort')
    login.set_defaults(handler = run_account_command)

    logout = sub.add_parser('logout', help = 'remove the stored credentials file')
    logout.set_defaults(handler = run_account_command)

    status = sub.add_parser('status', help = 'show which source the API key comes from')
    status.set_defaults(handler = run_account_command)

    parser.add_argument('--task', default = None, help = 'the todo task')
    parser.add_argument('--approve-all', action = 'store_true',
                        help = 'with --task: run tools that need approval without asking (default: refuse them)')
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
    if arg.approve_all and not arg.task:
        parser.error('--approve-all only works together with --task')
    if arg.command in {'login', 'logout', 'status'}:
        raise SystemExit(arg.handler(arg))
    run_agent(arg)


if __name__ == '__main__':
    main()
