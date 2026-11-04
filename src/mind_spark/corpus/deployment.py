"""Validate and safely install the fixed v0.1.0 corpus package."""

from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys

from mind_spark.corpus.indexing import (
    check_index_current,
    IndexBuildError,
    IndexBuildResult,
    build_index,
)
from mind_spark.corpus.work_document import WorkDocumentError, load_work_document


class CorpusDeploymentError(RuntimeError):
    """Raised when a candidate corpus cannot safely replace the current corpus."""


REQUIRED_WORK_TITLES = frozenset(
    {
        "1844年经济学哲学手稿",
        "关于费尔巴哈的提纲",
        "共产党宣言",
        "雇佣劳动与资本",
        "〈政治经济学批判〉序言",
        "工资、价格和利润",
        "路易·波拿巴的雾月十八日",
        "法兰西内战",
        "哥达纲领批判",
    }
)
_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _replace_directory(source: Path, destination: Path) -> None:
    os.replace(source, destination)


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _verify_original_files(originals: Path) -> None:
    if not originals.is_dir():
        raise CorpusDeploymentError("corpus package has no originals directory")
    for original in (path for path in originals.rglob("*") if path.is_file()):
        if not _HASH_PATTERN.fullmatch(original.stem):
            raise CorpusDeploymentError(
                f"original file is not named by its SHA-256: {original.name}"
            )
        if _file_sha256(original) != original.stem:
            raise CorpusDeploymentError(
                f"original file content does not match its SHA-256: {original.name}"
            )


def _copy_retained_originals(current: Path, candidate: Path) -> None:
    current_originals = current / "originals"
    if not current_originals.exists():
        return
    _verify_original_files(current_originals)
    candidate_originals = candidate / "originals"
    for old_source in (path for path in current_originals.rglob("*") if path.is_file()):
        relative_path = old_source.relative_to(current_originals)
        destination = candidate_originals / relative_path
        if destination.exists():
            if _file_sha256(destination) != _file_sha256(old_source):
                raise CorpusDeploymentError(
                    f"same original path has different content: {relative_path.as_posix()}"
                )
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(old_source, destination)


def _verify_required_works(candidate: Path) -> None:
    works = candidate / "works"
    if not works.is_dir():
        raise CorpusDeploymentError("corpus package has no works directory")
    try:
        documents = [
            load_work_document(path, candidate) for path in sorted(works.rglob("*.md"))
        ]
    except WorkDocumentError as error:
        raise CorpusDeploymentError(str(error)) from error
    titles = [document.metadata.title for document in documents]
    if len(titles) != len(set(titles)):
        raise CorpusDeploymentError("corpus package contains duplicate work titles")
    missing = sorted(REQUIRED_WORK_TITLES - set(titles))
    unexpected = sorted(set(titles) - REQUIRED_WORK_TITLES)
    if missing:
        raise CorpusDeploymentError(f"missing required works: {', '.join(missing)}")
    if unexpected:
        raise CorpusDeploymentError(f"unexpected works: {', '.join(unexpected)}")


_SQLITE_ACCESS_ERROR_CODES = {
    sqlite3.SQLITE_AUTH,
    sqlite3.SQLITE_BUSY,
    sqlite3.SQLITE_CANTOPEN,
    sqlite3.SQLITE_IOERR,
    sqlite3.SQLITE_LOCKED,
    sqlite3.SQLITE_PERM,
    sqlite3.SQLITE_PROTOCOL,
    sqlite3.SQLITE_READONLY,
}


def _is_sqlite_access_error(error: sqlite3.DatabaseError) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    return isinstance(code, int) and (code & 0xFF) in _SQLITE_ACCESS_ERROR_CODES


def _caused_by_access_error(error: BaseException) -> bool:
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, OSError) or (
            isinstance(current, sqlite3.DatabaseError)
            and _is_sqlite_access_error(current)
        ):
            return True
        current = current.__cause__ or current.__context__
    return False


def _check_corpus_ready(corpus_directory: Path) -> bool:
    """Check one corpus, preserving the difference between invalid and unreadable."""

    try:
        for directory in (
            corpus_directory,
            corpus_directory / "works",
            corpus_directory / "originals",
        ):
            try:
                mode = directory.stat().st_mode
            except FileNotFoundError:
                return False
            if not stat.S_ISDIR(mode):
                return False
        _verify_required_works(corpus_directory)
        _verify_original_files(corpus_directory / "originals")
        return check_index_current(
            corpus_directory / "works",
            corpus_directory / "index.db",
            corpus_directory,
        )
    except (CorpusDeploymentError, IndexBuildError) as error:
        if not _caused_by_access_error(error):
            return False
        raise CorpusDeploymentError(
            f"corpus could not be verified: {corpus_directory}: {error}"
        ) from error
    except sqlite3.DatabaseError as error:
        if not _is_sqlite_access_error(error):
            return False
        raise CorpusDeploymentError(
            f"corpus could not be verified: {corpus_directory}: {error}"
        ) from error
    except OSError as error:
        raise CorpusDeploymentError(
            f"corpus could not be verified: {corpus_directory}: {error}"
        ) from error


def is_corpus_ready(corpus_directory: Path) -> bool:
    """Return whether the fixed nine-work corpus and its index agree."""

    try:
        return _check_corpus_ready(corpus_directory)
    except CorpusDeploymentError:
        return False


def _remove_directory(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)


def bundled_corpus_directory() -> Path:
    """Return the read-only fixed corpus shipped with this build."""

    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root is not None:
        return Path(frozen_root) / "corpus-package"
    configured_package = os.environ.get("MINDSPARK_CORPUS_PACKAGE")
    if configured_package:
        return Path(configured_package).resolve()
    return Path(__file__).resolve().parents[3] / "corpus-package"


def recover_interrupted_corpus_switch(target_corpus: Path) -> bool:
    """Recover the best complete corpus left by an interrupted directory switch."""

    prepare_directory = target_corpus.with_name(f"{target_corpus.name}.prepare")
    previous_directory = target_corpus.with_name(f"{target_corpus.name}.previous")

    if _check_corpus_ready(target_corpus):
        _remove_directory(prepare_directory)
        _remove_directory(previous_directory)
        return True

    if _check_corpus_ready(previous_directory):
        _remove_directory(target_corpus)
        try:
            _replace_directory(previous_directory, target_corpus)
        except OSError as error:
            raise CorpusDeploymentError(
                f"corpus recovery failed while restoring previous data: {error}"
            ) from error
        if not _check_corpus_ready(target_corpus):
            raise CorpusDeploymentError(
                "restored corpus did not pass validation"
            )
        _remove_directory(prepare_directory)
        return True

    if _check_corpus_ready(prepare_directory):
        _remove_directory(target_corpus)
        _remove_directory(previous_directory)
        try:
            _replace_directory(prepare_directory, target_corpus)
        except OSError as error:
            raise CorpusDeploymentError(
                f"corpus recovery failed while promoting prepared data: {error}"
            ) from error
        if not _check_corpus_ready(target_corpus):
            raise CorpusDeploymentError(
                "promoted corpus did not pass validation"
            )
        return True

    _remove_directory(prepare_directory)
    _remove_directory(previous_directory)
    return False


def ensure_corpus_installed(
    package_directory: Path,
    target_corpus: Path,
) -> IndexBuildResult | None:
    """Recover or install the fixed corpus needed by the application."""

    if recover_interrupted_corpus_switch(target_corpus):
        return None
    return prepare_corpus(package_directory, target_corpus)


def prepare_corpus(package_directory: Path, target_corpus: Path) -> IndexBuildResult:
    """Validate, index, and switch in a complete local corpus package."""

    if not package_directory.is_dir():
        raise CorpusDeploymentError("corpus package directory does not exist")
    target_corpus.parent.mkdir(parents=True, exist_ok=True)
    prepare_directory = target_corpus.with_name(f"{target_corpus.name}.prepare")
    previous_directory = target_corpus.with_name(f"{target_corpus.name}.previous")
    if prepare_directory.exists() or previous_directory.exists():
        raise CorpusDeploymentError(
            "an earlier corpus switch needs attention before preparing another package"
        )

    try:
        shutil.copytree(package_directory, prepare_directory)
        candidate_index = prepare_directory / "index.db"
        candidate_index.unlink(missing_ok=True)
        if target_corpus.exists():
            _copy_retained_originals(target_corpus, prepare_directory)
        _verify_original_files(prepare_directory / "originals")
        _verify_required_works(prepare_directory)
        result = build_index(
            prepare_directory / "works",
            candidate_index,
            prepare_directory,
        )
    except (CorpusDeploymentError, IndexBuildError, OSError) as error:
        _remove_directory(prepare_directory)
        if isinstance(error, CorpusDeploymentError):
            raise
        raise CorpusDeploymentError(f"corpus preparation failed: {error}") from error

    if not target_corpus.exists():
        try:
            _replace_directory(prepare_directory, target_corpus)
        except OSError as error:
            _remove_directory(prepare_directory)
            raise CorpusDeploymentError(f"corpus switch failed: {error}") from error
        return result

    try:
        _replace_directory(target_corpus, previous_directory)
    except OSError as error:
        _remove_directory(prepare_directory)
        raise CorpusDeploymentError(f"corpus switch failed: {error}") from error
    try:
        _replace_directory(prepare_directory, target_corpus)
    except OSError as error:
        try:
            _replace_directory(previous_directory, target_corpus)
        except OSError as restore_error:
            raise CorpusDeploymentError(
                "corpus switch failed and the previous directory could not be restored"
            ) from restore_error
        finally:
            _remove_directory(prepare_directory)
        raise CorpusDeploymentError(f"corpus switch failed: {error}") from error
    _remove_directory(previous_directory)
    return result
