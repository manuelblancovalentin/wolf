"""Feature gates in a YAML-native Flowtool flow (`flows:` in a rendered
flow.<design>.yaml): which flow members a run actually leaves out.

A member can carry an `enabled:` condition over feature names, e.g.

    init_design_requirements:
      steps:
        - set_ocv:
        - tmr_set_place_distance:
            enabled: "tmr_design"

and Flowtool drops the member when the condition is false for the run's
enabled features (the document's top-level `features:` list, plus any
`features:` a flow declares for itself and the flows nested in it).
Conditions use `!`, `&&`, `||` and parentheses over feature names. A
condition this module cannot parse is treated as enabled -- a member is
only ever dropped on a condition that clearly evaluates false.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Optional

_TOKEN_RE = re.compile(r"\s*(?:(&&|\|\||!|\(|\))|([A-Za-z_][A-Za-z0-9_.-]*))")


class _ExpressionError(ValueError):
    pass


def _tokens(expression: str) -> list[str]:
    tokens: list[str] = []
    position = 0
    text = expression.strip()
    while position < len(text):
        match = _TOKEN_RE.match(text, position)
        if match is None or match.end() == position:
            raise _ExpressionError(f"unexpected text at {text[position:]!r}")
        tokens.append(match.group(1) or match.group(2))
        position = match.end()
    return tokens


def evaluate_feature_condition(expression: Any, features: Iterable[str]) -> Optional[bool]:
    """True/False for a condition over `features`, or None when it
    cannot be read (not a string, empty, or not valid syntax)."""
    if isinstance(expression, bool):
        return expression
    if not isinstance(expression, str) or not expression.strip():
        return None
    enabled = set(features)
    try:
        tokens = _tokens(expression)
    except _ExpressionError:
        return None
    position = 0

    def peek() -> Optional[str]:
        return tokens[position] if position < len(tokens) else None

    def take() -> str:
        nonlocal position
        if position >= len(tokens):
            raise _ExpressionError("unexpected end")
        token = tokens[position]
        position += 1
        return token

    def parse_or() -> bool:
        value = parse_and()
        while peek() == "||":
            take()
            right = parse_and()
            value = value or right
        return value

    def parse_and() -> bool:
        value = parse_not()
        while peek() == "&&":
            take()
            right = parse_not()
            value = value and right
        return value

    def parse_not() -> bool:
        if peek() == "!":
            take()
            return not parse_not()
        token = take()
        if token == "(":
            value = parse_or()
            if take() != ")":
                raise _ExpressionError("missing )")
            return value
        if token in ("&&", "||", ")"):
            raise _ExpressionError(f"unexpected {token!r}")
        return token in enabled

    try:
        result = parse_or()
    except _ExpressionError:
        return None
    if position != len(tokens):
        return None
    return result


def _feature_names(value: Any) -> set[str]:
    if isinstance(value, str):
        return {word for word in value.replace(",", " ").split() if word}
    if isinstance(value, list):
        return {item for item in value if isinstance(item, str) and item}
    return set()


def disabled_flow_members(document: Mapping[str, Any]) -> set[tuple[Optional[str], str]]:
    """{(parent flow, member)} pairs the run leaves out, plus
    (None, flow) for a flow under `flows:` whose own `enabled:` is
    false (left out wherever it is referenced)."""
    flows = document.get("flows")
    if not isinstance(flows, dict):
        return set()
    global_features = _feature_names(document.get("features"))
    disabled: set[tuple[Optional[str], str]] = set()

    def walk(name: str, body: Any, inherited: set[str]) -> None:
        if not isinstance(body, dict):
            return
        features = inherited | _feature_names(body.get("features"))
        steps = body.get("steps")
        if not isinstance(steps, list):
            return
        for item in steps:
            if not isinstance(item, dict):
                continue
            for member, member_body in item.items():
                if not isinstance(member, str):
                    continue
                if isinstance(member_body, dict) and "enabled" in member_body:
                    if evaluate_feature_condition(member_body["enabled"], features) is False:
                        disabled.add((name, member))
                        continue
                if isinstance(member_body, dict) and isinstance(member_body.get("steps"), list):
                    walk(member, member_body, features)

    for name, body in flows.items():
        if not isinstance(name, str):
            continue
        features = global_features | (_feature_names(body.get("features")) if isinstance(body, dict) else set())
        if isinstance(body, dict) and "enabled" in body:
            if evaluate_feature_condition(body["enabled"], features) is False:
                disabled.add((None, name))
        walk(name, body, global_features)
    return disabled


def member_conditions(document: Mapping[str, Any]) -> dict[tuple[Optional[str], str], str]:
    """{(parent flow, member): condition text} for every member with an
    `enabled:` condition, plus (None, flow) for a flow under `flows:`
    with one of its own -- regardless of whether it holds for any run."""
    flows = document.get("flows")
    if not isinstance(flows, dict):
        return {}
    conditions: dict[tuple[Optional[str], str], str] = {}

    def walk(name: str, body: Any) -> None:
        if not isinstance(body, dict) or not isinstance(body.get("steps"), list):
            return
        for item in body["steps"]:
            if not isinstance(item, dict):
                continue
            for member, member_body in item.items():
                if not isinstance(member, str) or not isinstance(member_body, dict):
                    continue
                if isinstance(member_body.get("enabled"), (str, bool)):
                    conditions[(name, member)] = str(member_body["enabled"])
                walk(member, member_body)

    for name, body in flows.items():
        if not isinstance(name, str):
            continue
        if isinstance(body, dict) and isinstance(body.get("enabled"), (str, bool)):
            conditions[(None, name)] = str(body["enabled"])
        walk(name, body)
    return conditions
