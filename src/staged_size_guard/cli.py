"""CLI entry point; no Git hooks are installed automatically."""

import argparse
import json
import sys

from . import __version__
from .core import DEFAULT_FILE_BYTES, InputError, Report, check_repository


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "error: invalid arguments; use --help for usage.\n")


def _positive(value: str) -> int:
    try:
        result = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("expected a positive integer") from None
    if result < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return result


def render_text(report: Report) -> str:
    lines = [f"file_too_large path={json.dumps(file.path, ensure_ascii=True)} "
             f"bytes={file.size_bytes} limit={report.max_file_bytes}"
             for file in report.files if file.exceeds_limit]
    if report.total_exceeds_limit:
        lines.append(f"total_too_large bytes={report.staged_total_bytes} limit={report.max_total_bytes}")
    for path in report.skipped_submodules:
        lines.append(f"submodule_skipped path={json.dumps(path, ensure_ascii=True)}")
    lines.append(f"{report.finding_count} finding(s), {len(report.files)} staged file(s), "
                 f"{report.staged_total_bytes} byte(s), {report.deleted_count} deletion(s).")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description="Check actual staged Git blobs against byte budgets.")
    parser.add_argument("--repo", default=".", help="repository or its subdirectory (default: current directory)")
    parser.add_argument("--max-file-bytes", type=_positive, default=DEFAULT_FILE_BYTES,
                        help="maximum bytes per staged file (default: 5242880)")
    parser.add_argument("--max-total-bytes", type=_positive,
                        help="optional maximum total bytes of changed staged files")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--version", action="version", version=f"staged-size-guard {__version__}")
    args = parser.parse_args(argv)
    try:
        report = check_repository(args.repo, args.max_file_bytes, args.max_total_bytes)
    except InputError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report.to_dict(), indent=2, ensure_ascii=True)
          if args.format == "json" else render_text(report))
    return 0 if report.ok else 1
