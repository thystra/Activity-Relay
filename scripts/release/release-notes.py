#!/usr/bin/env python3
"""Select the release notes for a version tag.

Usage: release-notes.py VERSION OUTPUT

Writes docs/releases/vVERSION.md when that file exists. Otherwise writes the
matching CHANGELOG.md section (from its "## [VERSION]" heading up to the next
"## [" heading). Exits non-zero when neither source exists.
"""
import pathlib
import re
import sys


def changelog_section(text: str, version: str) -> str | None:
    lines = text.splitlines()
    start = None
    heading = re.compile(r"^## \[" + re.escape(version) + r"\]( |$)")
    for i, line in enumerate(lines):
        if start is None:
            if heading.match(line):
                start = i
        elif line.startswith("## ["):
            return "\n".join(lines[start:i]).rstrip() + "\n"
    if start is None:
        return None
    return "\n".join(lines[start:]).rstrip() + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    version, output = argv[1], pathlib.Path(argv[2])
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-rc[1-9][0-9]*)?", version):
        print(f"invalid release version: {version}", file=sys.stderr)
        return 1
    notes = pathlib.Path("docs/releases") / f"v{version}.md"
    if notes.is_file():
        body = notes.read_text(encoding="utf-8")
        source = str(notes)
    else:
        changelog = pathlib.Path("CHANGELOG.md")
        body = changelog_section(changelog.read_text(encoding="utf-8"), version) if changelog.is_file() else None
        source = f"CHANGELOG.md ## [{version}]"
        if body is None:
            print(f"no release notes: {notes} is missing and CHANGELOG.md has no ## [{version}] section", file=sys.stderr)
            return 1
    if not body.strip():
        print(f"release notes from {source} are empty", file=sys.stderr)
        return 1
    output.write_text(body, encoding="utf-8")
    print(f"release_notes_source={source}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
