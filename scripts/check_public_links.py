#!/usr/bin/env python3
"""Deterministic integrity checks for Hugo's public/ output.

Verifies:
  - internal href/src targets resolve under public/
  - malformed root-relative absolute URLs (/https://..., /http://...) fail
  - external/special-scheme URIs are skipped (no network)
  - no :Zone.Identifier files remain in public/
"""

from __future__ import annotations

import html as html_lib
import re
import sys
import urllib.parse
from pathlib import Path

PUBLIC = Path("public")
SITE_ORIGIN = "https://ci.invalid"

ATTR_RE = re.compile(
    r"""(?:^|[\s<])(?:href|src)\s*=\s*(?:(["'])(.*?)\1|([^\s"'=<>`\\]+))""",
    re.IGNORECASE | re.DOTALL | re.MULTILINE,
)

SKIP_SCHEMES = (
    "http://",
    "https://",
    "mailto:",
    "tel:",
    "javascript:",
    "data:",
)


def strip_fragment_query(value: str) -> str:
    value = value.split("#", 1)[0]
    value = value.split("?", 1)[0]
    return value


def is_skippable(value: str) -> bool:
    lowered = value.strip().lower()
    if not lowered or lowered.startswith("#"):
        return True
    if lowered.startswith("//"):
        return True
    return any(lowered.startswith(scheme) for scheme in SKIP_SCHEMES)


def is_malformed_root_absolute_url(value: str) -> bool:
    lowered = value.strip().lower()
    return lowered.startswith("/http://") or lowered.startswith("/https://")


def html_url_path(html_path: Path) -> str:
    """Map public/foo/bar/index.html → /foo/bar/ and public/x.html → /x.html."""
    rel = html_path.relative_to(PUBLIC).as_posix()
    if rel.endswith("/index.html"):
        return "/" + rel[: -len("index.html")]
    if rel == "index.html":
        return "/"
    return "/" + rel


def resolve_internal(from_html: Path, raw: str) -> Path | None:
    """Resolve an internal reference the way a browser would under the site root."""
    raw = html_lib.unescape(raw.strip())
    raw = strip_fragment_query(raw)
    if not raw:
        return None

    decoded = urllib.parse.unquote(raw)
    base = SITE_ORIGIN + html_url_path(from_html)
    absolute = urllib.parse.urljoin(base, decoded)
    parsed = urllib.parse.urlparse(absolute)

    if parsed.scheme not in ("http", "https"):
        return None
    if parsed.netloc != urllib.parse.urlparse(SITE_ORIGIN).netloc:
        # Relative resolution escaped to another host somehow — treat as external skip.
        return None

    path = parsed.path or "/"
    # Directory URLs keep trailing slash semantics via index.html lookup later.
    rel = path.lstrip("/")
    return PUBLIC / rel if rel else PUBLIC


def path_exists(candidate: Path) -> bool:
    if candidate.is_file() or candidate.is_dir():
        return True
    if (candidate / "index.html").is_file():
        return True
    return False


def collect_refs(html_path: Path) -> list[str]:
    text = html_path.read_text(encoding="utf-8", errors="replace")
    values: list[str] = []
    for match in ATTR_RE.finditer(text):
        quoted = match.group(2)
        unquoted = match.group(3)
        value = quoted if quoted is not None else unquoted
        if value is None:
            continue
        values.append(value)
    return values


def display_path(candidate: Path) -> str:
    try:
        return candidate.relative_to(Path.cwd()).as_posix()
    except ValueError:
        return candidate.as_posix()


def main() -> int:
    if not PUBLIC.is_dir():
        print("ERROR: public/ directory not found. Build the site first.", file=sys.stderr)
        return 1

    errors: list[str] = []

    for zone in sorted(PUBLIC.rglob("*Zone.Identifier*")):
        errors.append(f"Zone.Identifier file present: {zone.as_posix()}")

    html_files = sorted(PUBLIC.rglob("*.html"))
    checked = 0
    skipped = 0

    for html_path in html_files:
        for value in collect_refs(html_path):
            if is_malformed_root_absolute_url(value):
                errors.append(
                    f"{html_path.as_posix()}: malformed root-relative absolute URL: {value!r}"
                )
                continue

            if is_skippable(value):
                skipped += 1
                continue

            candidate = resolve_internal(html_path, value)
            if candidate is None:
                skipped += 1
                continue

            checked += 1
            if not path_exists(candidate):
                errors.append(
                    f"{html_path.as_posix()}: broken internal link {value!r} -> {display_path(candidate)}"
                )

    print(
        f"Checked {checked} internal href/src refs across {len(html_files)} HTML files "
        f"({skipped} skipped external/special)."
    )

    if errors:
        print(f"FAILED with {len(errors)} issue(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("OK: all internal links resolve; no Zone.Identifier files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
