"""Markdown skills: on-demand instruction templates the agent can invoke.

A skill is a Markdown file with an optional YAML-lite frontmatter:

    ---
    name: review
    description: Review a path and output strict findings
    allowed_tools:
      - read_file
      - grep_file
    ---
    You are a strict code reviewer. Target path: $ARGUMENTS
    ...

Lookup precedence is project-local over user-global over builtin
(`.sling/skills/` -> `~/.sling/skills/` -> packaged builtin), so a project
can override a builtin skill of the same name. `$ARGUMENTS` in the body is
replaced with what the user typed after the skill name.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass
class Skill:
    name: str
    description: str
    prompt_template: str
    allowed_tools: list[str] = field(default_factory=list)


def _parse_skill_file(path: Path) -> Skill | None:
    try:
        text = path.read_text(encoding='utf-8')
    except OSError:
        return None
    name = path.stem
    description = ''
    allowed_tools: list[str] = []
    body = text

    m = _FRONTMATTER_RE.match(text)
    if m:
        front = m.group(1)
        body = text[m.end():]
        in_tools = False
        for line in front.splitlines():
            stripped = line.strip()
            if stripped.startswith('name:'):
                name = stripped.split(':', 1)[1].strip().strip('"').strip("'")
                in_tools = False
            elif stripped.startswith('description:'):
                description = stripped.split(':', 1)[1].strip().strip('"').strip("'")
                in_tools = False
            elif stripped.startswith('allowed_tools:'):
                in_tools = True
            elif in_tools and stripped.startswith('- '):
                allowed_tools.append(stripped[2:].strip())
            elif stripped and not stripped.startswith('- '):
                in_tools = False

    body = body.strip()
    if not name or not body:
        return None
    if body.startswith('---'):
        # an unterminated frontmatter: the file is malformed, skip it rather
        # than feeding the raw delimiters to the model as a prompt
        return None
    return Skill(name, description, body, allowed_tools)


def skill_dirs() -> list[Path]:
    """Search order: project-local, user-global, builtin. Later entries lose
    against earlier ones on name collisions."""
    here = Path(__file__).parent / 'builtin_skills'
    return [Path('.sling/skills'), Path.home() / '.sling' / 'skills', here]


def list_skills() -> list[Skill]:
    seen: dict[str, Skill] = {}
    for directory in reversed(skill_dirs()):
        if not directory.exists():
            continue
        for path in sorted(directory.glob('*.md')):
            skill = _parse_skill_file(path)
            if skill is not None:
                seen[skill.name] = skill
        for path in sorted(directory.glob('*/SKILL.md')):
            skill = _parse_skill_file(path)
            if skill is not None:
                seen[skill.name] = skill
    return sorted(seen.values(), key=lambda s: s.name)


def resolve_skill(name: str) -> Skill | None:
    for directory in skill_dirs():
        for candidate in (directory / f'{name}.md', directory / name / 'SKILL.md'):
            if candidate.exists():
                skill = _parse_skill_file(candidate)
                if skill is not None:
                    return skill
    return None


def render_skill(skill: Skill, arguments: str) -> str:
    """The prompt injected as a user message; $ARGUMENTS becomes the text
    typed after the skill name."""
    return skill.prompt_template.replace('$ARGUMENTS', arguments)
