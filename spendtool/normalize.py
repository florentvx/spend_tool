from __future__ import annotations

import re

_WS = re.compile(r"\s+")
_STAR_TOKEN = re.compile(r"\*\d*")
_TRAILING_NUMBER = re.compile(r"(?:\s+(?:#\d+|\d+))+$")


def normalize(description: str) -> str:
    text = description.upper()
    text = _STAR_TOKEN.sub(" ", text)
    text = _WS.sub(" ", text).strip()
    text = _TRAILING_NUMBER.sub("", text)
    return text.strip()
