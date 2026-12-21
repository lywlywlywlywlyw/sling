"""Interactive model picker for the CLI REPL: `/model` with no argument.

Fetches the model list from the configured endpoint and asks for a number.
The TUI has its own ModelPicker screen; this is the terminal-native twin.
"""
from sling.config import C, CONFIG


def pick_model(cfg = CONFIG) -> str | None:
    """Show the endpoint's models, return the chosen id (None on cancel)."""
    try:
        from openai import OpenAI
        with OpenAI(api_key = cfg.api_key, base_url = cfg.base_url,
                    max_retries = 0, timeout = 15) as client:
            models = sorted(m.id for m in client.models.list().data)
    except Exception as error:
        print(C.err(f'could not fetch the model list: {type(error).__name__}: {error}'))
        return None
    if not models:
        print(C.err('the endpoint returned no models'))
        return None

    print(C.dim(f"models at {cfg.base_url} (current: {cfg.model_main}):"))
    for index, name in enumerate(models, 1):
        marker = C.ok(' ->') if name == cfg.model_main else '    '
        print(f'{marker} {index:>2}. {name}')
    try:
        raw = input(C.prompt('number or name (empty cancels) -> ')).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if not raw or raw.startswith('/'):
        # empty cancels; a stray slash command here cancels too instead of
        # being validated as a model name
        if raw:
            print(C.warn('cancelled (type /help at the main prompt)'))
        return None
    if raw.isdigit() and 1 <= int(raw) <= len(models):
        return models[int(raw) - 1]
    if raw in models:
        return raw
    print(C.err(f'no model named {raw!r} in the list'))
    return None
