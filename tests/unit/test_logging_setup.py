from pathlib import Path

from persona_atlas.logging_setup import configure_application_logging
from persona_atlas.paths import resolve_app_paths


def test_application_log_is_written_to_local_data(tmp_path: Path) -> None:
    paths = resolve_app_paths(tmp_path)
    logger = configure_application_logging(paths)

    logger.info("application started")
    for handler in logger.handlers:
        handler.flush()

    content = (paths.logs / "app.log").read_text(encoding="utf-8")
    assert "application started" in content
