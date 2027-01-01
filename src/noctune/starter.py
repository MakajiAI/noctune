"""`noctune init`: writes the example configs, the questions and the AI head files into a folder of the user's own.

They are ordinary files at the top of the repository. The wheel carries a copy inside the package (see pyproject.toml),
because somebody who only ran `pip install noctune` has no repository.
"""
from __future__ import annotations

import shutil
from pathlib import Path

INSIDE = "starter"  # the folder in the installed package
FOLDERS = ("configs", "questions", "heads")


def source() -> Path:
    here = Path(__file__).resolve().parent
    return here / INSIDE if (here / INSIDE).is_dir() else here.parents[1]


def write_starter(folder: Path) -> bool:
    """False, and nothing is touched, when the folder already holds something."""
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        return False
    for name in FOLDERS:
        shutil.copytree(source() / name, folder / name, ignore=shutil.ignore_patterns("local", "__pycache__"))
    return True
