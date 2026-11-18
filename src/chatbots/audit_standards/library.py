"""Upload check for audit-standards markdown."""

from __future__ import annotations

from chatbots.audit_standards.preprocess.validator import lint_markdown, meta_from_markdown


def validate_markdown(text: str) -> tuple[dict | None, list[str]]:
    """Return the sidecar payload, or the lint errors that rejected the file."""
    lint = lint_markdown(text)
    if not lint.ok:
        return None, list(lint.errors)
    return meta_from_markdown(text, lint), []
