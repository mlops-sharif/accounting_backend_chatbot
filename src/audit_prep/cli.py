"""Entry point kept so ``uv run audit-prep`` still runs the standards chatbot CLI."""

from chatbots.audit_standards.cli import app

__all__ = ["app"]
