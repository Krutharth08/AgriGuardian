"""Shared request-validation types.

Lengths mirror the database column sizes so oversized input is rejected with a
422 instead of failing inside PostgreSQL with a 500.
"""
from typing import Annotated

from pydantic import StringConstraints


def RequiredText(max_length: int):
    """Trimmed text that must contain at least one non-space character."""
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)]


def OptionalText(max_length: int):
    """Trimmed optional text; callers convert an empty string to None."""
    return Annotated[str, StringConstraints(strip_whitespace=True, max_length=max_length)]


def blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def reject_nulls(model, names: tuple[str, ...]) -> None:
    """Raise when a PATCH explicitly sets a required column to null."""
    for name in names:
        if name in model.model_fields_set and getattr(model, name) is None:
            raise ValueError(f"{name} cannot be null")
