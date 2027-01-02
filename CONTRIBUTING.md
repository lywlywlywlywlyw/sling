# Contributing to sling

Thanks for helping! Bug reports, ideas and pull requests are all welcome.

[中文版贡献指南](CONTRIBUTING.zh-CN.md)

sling is a small, complete coding agent you can read end to end — that
philosophy extends to how we collaborate: a short, visible process where
nobody wastes time on duplicate work.

## How to claim an issue (please read first)

Every open issue has a task designed to be done by one person. To keep two
people from doing the same work:

1. **Star this repository.** This is how we tell a person behind an account
   from a fully automated one — an AI working alone usually can't star a repo.
2. **Comment on the issue** saying you want to take it, with a one-line
   introduction of yourself. We can't verify who anyone is, but a short hello
   helps.
3. **Wait to be assigned.** Once the issue is assigned to you, open your
   pull request against it.

Pull requests opened before claiming may be closed unmerged — no hard
feelings; star, claim, wait for assignment, and reopen or resubmit.

**Using AI to help is completely fine.** We just don't accept work done
fully by AI with no human involved: you review and verify what you submit,
and say so. Several merged contributions were drafted with AI assistance and
reviewed by a human — that's the intended split.

## Set up

Requires [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you).

```sh
git clone https://github.com/lywlywlywlywlyw/sling
cd sling
uv sync --locked
```

## Before you open a pull request

```sh
python3 scripts/check_sensitive.py  # scan committed files for secrets/paths
uv run --locked pytest tests/       # offline test suite
uv run --locked ruff check src      # lint
```

Both must pass. CI runs the same checks on Python 3.12 and 3.13.

A few house rules that keep sling sling-sized:

- **One file per subsystem.** Fixes stay inside the file that owns the
  behavior (`agent.py`, `tui.py`, `tool/box.py`, ...) instead of adding new
  layers. If your fix needs a new module, mention why in the PR.
- **Readable errors.** When a tool call fails, return one line a model can
  act on (see `grep_file`'s invalid-pattern error for the house style) —
  not a traceback.
- **Tests protect real behavior.** A bug fix comes with a regression test
  that fails on the old code. No tests that just repeat the implementation.
- **READMEs in sync.** User-facing changes update both `README.md` and
  `README_zh.md`.

## Code style

- Plain, readable names. Python 3.12, type hints where they carry weight.
- Ruff keeps the baseline: syntax and definite-name errors only, no
  decorative rules. Keep imports and formatting as they are.
- No new dependencies without discussing it on the issue first — the
  five-dependency `[project]` table in `pyproject.toml` is intentional.

## Reporting bugs

Open an issue with: what you ran (command + model + OS), what you expected,
what happened instead, and the relevant slice of `/trace` output if it's a
tool-call problem. For security-sensitive behavior (permission boundaries,
deny lists, sandbox escapes), say so in the issue title so it gets triaged
first.

## License

By contributing, you agree that your contributions are licensed under the
[MIT License](LICENSE).
