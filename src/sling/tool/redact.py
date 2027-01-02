"""Mask secrets before text reaches the model context or a session file.

Matches by shape, so it only knows the formats listed below: a plain password
has no shape to match. Kept free of sling imports on purpose: the TUI needs it
at import time, before sling.config may be loaded.
"""
import re

MASK = '[redacted]'

# Not inside a longer word ("task-..."), but right after an escaped newline is
# fine: tool call arguments are JSON, where a new line is a literal \n.
_START = r'(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))'
_PEM_NAME = r'(?:[A-Z]+ ){0,3}PRIVATE KEY(?: BLOCK)?-----'

_SECRET = re.compile('|'.join((
    # no quotes inside a key block, so a match never runs past a JSON string,
    # and no second BEGIN, so a file full of them stays fast;
    # a block that was cut off is masked as far as it still looks like a key
    rf'-----BEGIN {_PEM_NAME}(?:(?:(?!-----BEGIN)[^"]){{0,20000}}?-----END {_PEM_NAME}'
    r'|(?:(?:\s|\\[nrt])+(?:\d+\t)?[A-Za-z0-9+/=]{16,})*)',
    # a real token has a digit, and a real key a digit or a capital letter;
    # "Bearer authentication-..." and "sk-loading-spinner-..." have neither
    rf'(?P<keep>{_START}(?i:bearer)[ \t]+)(?=[A-Za-z._~+/=-]{{0,200}}\d)[A-Za-z0-9._~+/=-]{{20,}}',
    # the AWS secret has no prefix of its own, only the name in front gives it away
    r'(?P<aws>(?i:secret_?access_?key)["\'\\ \t]*[:=]["\'\\ \t]*)[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=])',
    rf'{_START}sk-(?=[a-z_-]{{0,200}}[A-Z0-9])[A-Za-z0-9_-]{{20,}}',
    rf'{_START}gh[pousr]_[A-Za-z0-9]{{26,}}',
    rf'{_START}github_pat_[A-Za-z0-9_]{{28,}}',
    rf'{_START}(?:AKIA|ASIA)[A-Z0-9]{{16}}(?![A-Za-z0-9])',
)))
# the line numbers read_file adds stay readable
_LINE = re.compile(r'( *\d+\t)?[^\r\n]+')


def _mask(match: re.Match) -> str:
    keep = match['keep'] or match['aws'] or ''
    return keep + _LINE.sub(rf'\1{MASK}', match[0][len(keep):])


def redact(value):
    """Return a copy with every known secret masked. Takes a string, or the
    lists and dicts a session is made of."""
    if isinstance(value, str):
        return _SECRET.sub(_mask, value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    return value


_ESCAPE = re.compile(r'\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))')
_INVISIBLE = re.compile(r'[\u200b-\u200d\ufeff\u00ad]')
_SHELL_CONCAT = re.compile(r'""|\'\'')
_SHELL_BS = re.compile(r'\\([\[\]A-Za-z])')


def _normalize_for_mask(text: str, *, shell: bool = False) -> str:
    """Normalize escapes, invisible chars, and shell concatenation before mask matching."""
    text = _ESCAPE.sub(lambda m: chr(int(m.group(1) or m.group(2), 16)), text)
    text = _INVISIBLE.sub('', text)
    if shell:
        text = _SHELL_CONCAT.sub('', text)
        text = _SHELL_BS.sub(r'\1', text)
    return text


def count_masks(text: str, *, shell: bool = False) -> int:
    """Count occurrences of MASK in text after normalizing common obfuscations."""
    return _normalize_for_mask(text, shell=shell).count(MASK)


def contains_mask(text: str, *, shell: bool = False) -> bool:
    """Return True if text contains MASK after normalizing common obfuscations."""
    return count_masks(text, shell=shell) > 0
