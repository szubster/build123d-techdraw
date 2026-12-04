"""Shared helpers and environment configuration for ``build123d_techdraw.testing``."""

from __future__ import annotations

import difflib
import os
import re
from pathlib import Path

UPDATE_GOLDENS_ENV_VAR = "TECHDRAW_UPDATE_GOLDENS"
DIFF_DIR_ENV_VAR = "TECHDRAW_DIFF_DIR"

TESTING_INSTALL_HINT = (
    "This visual regression feature requires the optional 'testing' dependency. "
    "Install it with: pip install 'build123d-techdraw[testing]'"
)

_TRUTHY_ENV = frozenset({"1", "true", "yes", "on"})
_FALSY_ENV = frozenset({"", "0", "false", "no", "off"})
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9._-]+")


def should_update_goldens(update: bool | None = None) -> bool:
    """Resolve whether missing/changed golden baselines should be written instead of failing."""
    if update is not None:
        return update
    raw = os.environ.get(UPDATE_GOLDENS_ENV_VAR)
    if raw is None:
        return False
    normalized = raw.strip().lower()
    if normalized in _TRUTHY_ENV:
        return True
    if normalized in _FALSY_ENV:
        return False
    raise ValueError(
        f"Invalid {UPDATE_GOLDENS_ENV_VAR} value {raw!r}; expected '0', '1', 'false', or 'true'."
    )


def resolve_diff_dir(diff_dir: Path | str | None = None) -> Path | None:
    """Resolve the diagnostic diff output directory from argument or ``TECHDRAW_DIFF_DIR``."""
    if diff_dir is not None:
        return Path(diff_dir)
    raw = os.environ.get(DIFF_DIR_ENV_VAR, "").strip()
    return Path(raw) if raw else None


def sanitize_artifact_stem(label: str) -> str:
    """Convert an assertion label into a filesystem-safe filename stem."""
    cleaned = _SAFE_STEM_RE.sub("_", label).strip("._-")
    return cleaned or "diff"


def format_unified_diff(
    expected_text: str,
    actual_text: str,
    *,
    fromfile: str = "expected",
    tofile: str = "actual",
    max_lines: int = 80,
) -> str:
    """Return a bounded unified diff between ``expected_text`` and ``actual_text``."""
    lines = list(
        difflib.unified_diff(
            expected_text.splitlines(),
            actual_text.splitlines(),
            fromfile=fromfile,
            tofile=tofile,
            lineterm="",
        )
    )
    if not lines:
        return ""
    if len(lines) <= max_lines:
        return "\n".join(lines)
    omitted = len(lines) - max_lines
    return "\n".join([*lines[:max_lines], f"... ({omitted} more diff lines truncated)"])


def write_text_artifact(path: Path, content: str) -> Path:
    """Write UTF-8 text creating parent directories as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def write_bytes_artifact(path: Path, content: bytes) -> Path:
    """Write binary payload creating parent directories as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path
