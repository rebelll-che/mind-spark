"""Locate the bundled local corpus package."""

from __future__ import annotations

import os
from pathlib import Path
import sys


def bundled_corpus_directory() -> Path:
    """Return the read-only fixed corpus shipped with this build."""

    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root is not None:
        return Path(frozen_root) / "corpus-package"
    configured_package = os.environ.get("MINDSPARK_CORPUS_PACKAGE")
    if configured_package:
        return Path(configured_package).resolve()
    return Path(__file__).resolve().parents[3] / "corpus-package"
