"""Operational logging that never intentionally records conversation content."""

from __future__ import annotations

import logging

from persona_atlas.paths import AppPaths, ensure_app_directories


def configure_application_logging(paths: AppPaths) -> logging.Logger:
    """Write startup, migration and crash information to the local log folder."""

    ensure_app_directories(paths)
    logger = logging.getLogger("persona_atlas")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in tuple(logger.handlers):
        handler.close()
        logger.removeHandler(handler)
    handler = logging.FileHandler(paths.logs / "app.log", encoding="utf-8")
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    logger.addHandler(handler)
    return logger
