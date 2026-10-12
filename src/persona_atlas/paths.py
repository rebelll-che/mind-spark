"""Local filesystem paths used by Persona Atlas."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Resolved locations for local application data."""

    root: Path
    user_db: Path
    backups: Path
    corpus: Path
    originals: Path
    works: Path
    index_db: Path
    logs: Path


def resolve_app_paths(local_app_data: Path | None = None) -> AppPaths:
    """Resolve application paths below the Windows local application directory."""

    if local_app_data is None:
        configured_path = os.environ.get("LOCALAPPDATA", "").strip()
        if not configured_path:
            raise RuntimeError("LOCALAPPDATA is not configured")
        local_app_data = Path(configured_path)

    root = local_app_data / "PersonaAtlas"
    corpus = root / "corpus"
    return AppPaths(
        root=root,
        user_db=root / "user.db",
        backups=root / "backups",
        corpus=corpus,
        originals=corpus / "originals",
        works=corpus / "works",
        index_db=corpus / "index.db",
        logs=root / "logs",
    )


def ensure_app_directories(paths: AppPaths) -> None:
    """Create directories needed by the app without creating database files."""

    for directory in (
        paths.root,
        paths.backups,
        paths.originals,
        paths.works,
        paths.logs,
    ):
        directory.mkdir(parents=True, exist_ok=True)
