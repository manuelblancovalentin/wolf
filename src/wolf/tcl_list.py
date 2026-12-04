"""A small, real Tcl list parser -- enough for the dict/list text Cadence
tools write into `flow.metrics`' own `metadata` entries. Follows Tcl's
own list rules (whitespace-separated words; `{...}` groups verbatim with
nested braces; `"..."` groups with backslash substitution; a backslash
outside braces escapes the next character), not a regex approximation.
"""

from __future__ import annotations

from typing import Any

_WHITESPACE = " \t\n\r\f\v"
_BACKSLASH_MAP = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "{": "{", "}": "}"}


class TclParseError(ValueError):
    pass


def split_list(text: str) -> list[str]:
    """Split one level of a Tcl list into its words, each still raw text
    (a braced word loses only its own outer braces)."""
    words: list[str] = []
    index, length = 0, len(text)
    while True:
        while index < length and text[index] in _WHITESPACE:
            index += 1
        if index >= length:
            return words
        character = text[index]
        if character == "{":
            depth, start = 1, index + 1
            index += 1
            while index < length and depth:
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == "{":
                    depth += 1
                elif text[index] == "}":
                    depth -= 1
                index += 1
            if depth:
                raise TclParseError("unbalanced braces")
            words.append(text[start:index - 1])
            if index < length and text[index] not in _WHITESPACE:
                raise TclParseError("extra characters after close-brace")
        elif character == '"':
            index += 1
            chunk: list[str] = []
            while index < length and text[index] != '"':
                if text[index] == "\\" and index + 1 < length:
                    chunk.append(_BACKSLASH_MAP.get(text[index + 1], text[index + 1]))
                    index += 2
                    continue
                chunk.append(text[index])
                index += 1
            if index >= length:
                raise TclParseError("unterminated quote")
            index += 1
            words.append("".join(chunk))
            if index < length and text[index] not in _WHITESPACE:
                raise TclParseError("extra characters after close-quote")
        else:
            chunk = []
            while index < length and text[index] not in _WHITESPACE:
                if text[index] == "\\" and index + 1 < length:
                    chunk.append(_BACKSLASH_MAP.get(text[index + 1], text[index + 1]))
                    index += 2
                    continue
                chunk.append(text[index])
                index += 1
            words.append("".join(chunk))


def split_dict(text: str) -> dict[str, str]:
    """One level of a Tcl dict: an even-length list read as key/value
    pairs, values left as raw text for the caller to parse further. A
    later duplicate key wins, as in Tcl itself."""
    words = split_list(text)
    if len(words) % 2:
        raise TclParseError("dict has an odd number of words")
    return {words[index]: words[index + 1] for index in range(0, len(words), 2)}


def to_number(word: str) -> Any:
    """`int`/`float` when `word` is one, else `word` unchanged."""
    try:
        return int(word)
    except ValueError:
        pass
    try:
        return float(word)
    except ValueError:
        return word
