"""Lossless metadata formatting for simple comma tags and complex JSON tag lists."""

from __future__ import annotations

import json


def format_tags(tags: tuple[str, ...]) -> str:
    """Use friendly comma text when lossless, otherwise preserve exact tags as JSON."""
    if any(tag.strip() != tag or any(c in tag for c in ',[\r\n"') for tag in tags):
        return json.dumps(list(tags), ensure_ascii=False)
    return ", ".join(tags)


def parse_tags(text: str) -> tuple[str, ...]:
    """Read comma-separated tags or a JSON string list; never execute metadata."""
    if text.lstrip().startswith("["):
        try:
            value = json.loads(text)
        except (ValueError, RecursionError) as error:
            raise ValueError("Tags must be comma-separated text or a JSON list of strings.") from error
        if not isinstance(value, list) or any(not isinstance(tag, str) for tag in value):
            raise ValueError("A JSON tags list must contain only strings.")
        return tuple(value)
    return tuple(part.strip() for part in text.split(",") if part.strip())
