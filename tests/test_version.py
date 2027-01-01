import sys
from importlib.metadata import version

import pytest

from sling.main import main


def test_version_flag(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["sling", "--version"])

    with pytest.raises(SystemExit) as exc:
        main()

    captured = capsys.readouterr()

    assert exc.value.code == 0
    assert captured.out.strip() == f"sling {version('sling')}"
