"""Store the API key and endpoint settings in the user's home directory.

`sling login` writes ~/.sling/credentials.json; `sling logout` removes it;
`sling status` reports which source the key currently comes from. At startup
`apply_credentials()` copies the stored values into the process environment
before any .env is loaded, giving the precedence:

    real environment variables  >  sling login  >  project .env

This module must stay importable without an API key and must not import
sling.config (which raises at import time when no key is configured).
"""
import contextlib
import getpass
import json
import os
import sys
from pathlib import Path

CREDENTIALS_DIR = Path.home() / '.sling'
CREDENTIALS_PATH = CREDENTIALS_DIR / 'credentials.json'

# credentials.json field -> environment variable read by sling.config
ENV_MAP = {
    'api_key': 'SLING_API_KEY',
    'base_url': 'SLING_BASE_URL',
    'model': 'SLING_MODEL',
    'sub_model': 'SLING_SUB_MODEL',
    'provider': 'SLING_PROVIDER',
    'reasoning_effort': 'SLING_REASONING_EFFORT',
}
SETTINGS = ('provider', 'base_url', 'model', 'sub_model', 'reasoning_effort')


def load_credentials() -> dict:
    try:
        data = json.loads(CREDENTIALS_PATH.read_text(encoding='utf-8'))
    except (FileNotFoundError, OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_credentials(data: dict) -> None:
    """Write the file atomically; POSIX-only 0600 (on Windows the file is
    protected by the user-profile ACLs)."""
    CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
    temporary = CREDENTIALS_PATH.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(CREDENTIALS_PATH)
    if os.name == 'posix':
        with contextlib.suppress(OSError):
            CREDENTIALS_PATH.chmod(0o600)


def mask(value: str | None) -> str:
    if not value:
        return 'not set'
    if len(value) <= 10:
        return value[:2] + '...'
    return f'{value[:6]}...{value[-4:]}'


def apply_credentials() -> None:
    """Copy stored values into the environment for anything the real
    environment does not already provide. load_dotenv() never overrides
    variables that are already set, so the precedence holds."""
    if os.environ.get('SLING_API_KEY') or os.environ.get('DEEPSEEK_API_KEY'):
        return
    creds = load_credentials()
    if not creds.get('api_key'):
        return
    for name, variable in ENV_MAP.items():
        value = creds.get(name)
        if value and not os.environ.get(variable):
            os.environ[variable] = str(value)


def _ask(prompt: str, secret: bool = False) -> str:
    """Interactive prompt. With a piped/absent stdin (scripts, tests) there is
    no one to answer, so return empty instead of blocking or crashing."""
    if not sys.stdin.isatty():
        return ''
    try:
        return (getpass.getpass(prompt) if secret else input(prompt)).strip()
    except EOFError:
        return ''


def login_cmd(args) -> int:
    creds = load_credentials()
    print(f'sling login — stores API settings in {CREDENTIALS_PATH}')
    print('Leave a prompt empty to keep the stored value.\n')
    updated = dict(creds)

    if getattr(args, 'key', None):
        updated['api_key'] = args.key.strip()
    else:
        entered = _ask(f'API key [{mask(creds.get("api_key"))}]: ', secret=True)
        if entered:
            updated['api_key'] = entered
    if not updated.get('api_key'):
        print('No API key entered; nothing saved.', file=sys.stderr)
        return 1

    for field, label in (
        ('base_url', 'Base URL'),
        ('model', 'Model'),
        ('sub_model', 'Sub-agent model'),
        ('reasoning_effort', 'Reasoning effort'),
    ):
        flag_value = getattr(args, field, None)
        if flag_value:
            updated[field] = flag_value.strip()
            continue
        entered = _ask(f'{label} [{creds.get(field) or "default"}]: ')
        if entered:
            updated[field] = entered

    provider = getattr(args, 'provider', None)
    if provider:
        updated['provider'] = provider.strip().lower()
    else:
        current = creds.get('provider', '')
        entered = _ask(f'Provider deepseek/openai [{current or "deepseek"}]: ').lower()
        if entered:
            updated['provider'] = entered
    if updated.get('provider') and updated['provider'] not in {'deepseek', 'openai'}:
        print(f'Unsupported provider: {updated["provider"]}', file=sys.stderr)
        return 2

    save_credentials(updated)
    print(f'\nSaved to {CREDENTIALS_PATH}.')
    print('sling reads these after real environment variables and before any .env.')
    print(f'  api key: {mask(updated["api_key"])}')
    for field in SETTINGS:
        if updated.get(field):
            print(f'  {field}: {updated[field]}')
    return 0


def logout_cmd() -> int:
    try:
        CREDENTIALS_PATH.unlink(missing_ok=True)
        print(f'Removed {CREDENTIALS_PATH}.')
    except OSError as error:
        print(f'Could not remove {CREDENTIALS_PATH}: {error}', file=sys.stderr)
        return 1
    return 0


def _dotenv_key() -> tuple[str, str] | None:
    """First SLING_API_KEY / DEEPSEEK_API_KEY found in the nearest .env."""
    try:
        from dotenv import find_dotenv
        path = find_dotenv(usecwd=True)
    except Exception:
        return None
    if not path or not Path(path).is_file():
        return None
    try:
        lines = Path(path).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return None
    for line in lines:
        line = line.strip()
        for name in ('SLING_API_KEY', 'DEEPSEEK_API_KEY'):
            if line.startswith(f'{name}='):
                value = line.partition('=')[2].strip().strip('"').strip("'")
                if value:
                    return path, name
    return None


def status_cmd() -> int:
    creds = load_credentials()
    present = 'present' if creds else 'absent'
    print(f'credentials file: {CREDENTIALS_PATH} ({present})')
    if creds:
        print(f'  api key: {mask(creds.get("api_key"))}')
        for field in SETTINGS:
            if creds.get(field):
                print(f'  {field}: {creds[field]}')

    env_key = os.environ.get('SLING_API_KEY') or os.environ.get('DEEPSEEK_API_KEY')
    if env_key:
        print(f'active key source: environment ({mask(env_key)})')
    elif creds.get('api_key'):
        print(f'active key source: {CREDENTIALS_PATH}')
    else:
        found = _dotenv_key()
        if found:
            print(f'active key source: {found[0]} ({found[1]})')
        else:
            print('active key source: none — run "sling login" or set SLING_API_KEY')
            return 1
    return 0
