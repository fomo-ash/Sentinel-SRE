"""Conservative range-selector checks for configured Prometheus queries."""

import re

_DURATION = re.compile(r"(\d+)(ms|s|m|h|d|w|y)")
_SECONDS = {
    "ms": 0.001,
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 604800,
    "y": 31536000,
}


def _unquote(query: str) -> str:
    """Remove quoted label values without treating their brackets as selectors."""
    output = []
    quote = None
    escaped = False
    for char in query:
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            output.append(" ")
        elif char in ('"', "'", "`"):
            quote = char
            output.append(" ")
        else:
            output.append(char)
    if quote:
        raise ValueError("unterminated PromQL string")
    return "".join(output)


def validate_query_window(query: str, window_minutes: int) -> None:
    """Require supported range selectors to match the declared window.

    This is a conservative configuration check, not a complete PromQL parser.
    """
    plain = _unquote(query)
    if re.search(r"\boffset\b|@", plain):
        raise ValueError(
            "offset and @ modifiers are unsupported in strict window checks"
        )
    selectors = re.findall(r"\[([^\[\]]+)\]", plain)
    if (
        not selectors
        or plain.count("[") != len(selectors)
        or plain.count("]") != len(selectors)
    ):
        raise ValueError(
            "query needs supported range selectors in strict window checks"
        )
    for selector in selectors:
        parts = list(_DURATION.finditer(selector))
        if not parts or "".join(part.group(0) for part in parts) != selector:
            raise ValueError(
                "subqueries or unsupported range selectors are not allowed"
            )
        seconds = sum(int(part.group(1)) * _SECONDS[part.group(2)] for part in parts)
        if seconds != window_minutes * 60:
            raise ValueError("query range selector must match window_minutes")
