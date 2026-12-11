"""Project-maintainer command for converting source files to Markdown drafts."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from mind_spark.corpus.conversion import CorpusConversionError, convert_source


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mind-spark-corpus")
    commands = parser.add_subparsers(dest="command", required=True)
    convert = commands.add_parser("convert", help="convert one source to a Markdown draft")
    convert.add_argument("source", type=Path)
    convert.add_argument("output", type=Path)
    return parser


def main(arguments: list[str] | None = None) -> int:
    """Run a corpus maintenance command."""

    options = _parser().parse_args(arguments)
    try:
        if options.output.exists():
            raise FileExistsError(f"output already exists: {options.output}")
        markdown = convert_source(options.source)
        options.output.parent.mkdir(parents=True, exist_ok=True)
        with options.output.open("x", encoding="utf-8", newline="\n") as output:
            output.write(markdown)
        print(f"Draft written: {options.output}")
        return 0
    except (CorpusConversionError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
