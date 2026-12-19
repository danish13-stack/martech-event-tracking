"""Check one incoming event against the envelope rules and the tracking plan.

Returns a list of Problems. Empty list = valid. Every problem has a code (for
grouping on the dashboard) and a message that says exactly what to fix.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

from .plan import PropertySpec, TrackingPlan

ENVELOPE_TYPES = {"track", "page", "identify"}
MAX_ID_LENGTH = 128


@dataclass(frozen=True)
class Problem:
    code: str
    message: str


def parse_ts(value) -> datetime | None:
    """ISO 8601 with a timezone, as the SDK's toISOString() sends. Anything else is None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None  # ambiguous: we can't tell whose clock it is
    return dt.astimezone(timezone.utc)


def _describe(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return f"boolean {str(value).lower()}"
    if isinstance(value, (int, float)):
        return f"number {value}"
    if isinstance(value, str):
        shown = value if len(value) <= 40 else value[:37] + "..."
        return f'string "{shown}"'
    return type(value).__name__


def _check_property(value, spec: PropertySpec) -> Problem | None:
    t = spec.type
    if t == "string":
        ok = isinstance(value, str)
    elif t == "integer":
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif t == "number":
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    elif t == "boolean":
        ok = isinstance(value, bool)
    else:  # enum
        if not isinstance(value, str):
            return Problem("wrong_type", f"{spec.name}: expected one of {list(spec.values)}, got {_describe(value)}")
        if value not in spec.values:
            return Problem("invalid_enum", f'{spec.name}: "{value}" is not allowed; use one of {list(spec.values)}')
        return None
    if ok:
        return None
    return Problem("wrong_type", f"{spec.name}: expected {t}, got {_describe(value)}")


def _check_envelope(raw: dict) -> list[Problem]:
    problems = []

    def bad(msg):
        problems.append(Problem("invalid_envelope", msg))

    event_id = raw.get("event_id")
    if not isinstance(event_id, str) or not event_id.strip():
        bad("event_id is missing")
    elif len(event_id) > MAX_ID_LENGTH:
        bad(f"event_id is longer than {MAX_ID_LENGTH} characters")

    if raw.get("type") not in ENVELOPE_TYPES:
        bad(f"type must be one of {sorted(ENVELOPE_TYPES)}, got {_describe(raw.get('type'))}")

    anon = raw.get("anonymous_id")
    if not isinstance(anon, str) or not anon.strip():
        bad("anonymous_id is missing")
    elif len(anon) > MAX_ID_LENGTH:
        bad(f"anonymous_id is longer than {MAX_ID_LENGTH} characters")

    user = raw.get("user_id")
    if user is not None and (not isinstance(user, str) or len(user) > MAX_ID_LENGTH):
        bad("user_id must be a string (or null)")

    if parse_ts(raw.get("timestamp")) is None:
        bad("timestamp must be ISO 8601 with a timezone, e.g. 2026-12-19T10:00:00.000Z")

    if raw.get("properties") is not None and not isinstance(raw.get("properties"), dict):
        bad("properties must be an object")
    if raw.get("context") is not None and not isinstance(raw.get("context"), dict):
        bad("context must be an object")
    return problems


def validate_event(raw, plan: TrackingPlan, allow_unknown_properties: bool = False) -> list[Problem]:
    if not isinstance(raw, dict):
        return [Problem("invalid_envelope", "event is not a JSON object")]

    problems = _check_envelope(raw)
    if problems:
        return problems  # don't judge the contents if the envelope itself is broken

    etype = raw["type"]
    if etype == "identify":
        if not raw.get("user_id"):
            return [Problem("missing_user_id", "identify needs a user_id")]
        if raw.get("traits") is not None and not isinstance(raw.get("traits"), dict):
            return [Problem("invalid_envelope", "traits must be an object")]
        return []

    name = raw.get("event")
    if not isinstance(name, str) or not name.strip():
        return [Problem("missing_event_name", "event name is missing")]
    if etype == "page" and name != "Page Viewed":
        return [Problem("invalid_envelope", f'a page event must be named "Page Viewed", got "{name}"')]

    spec = plan.events.get(name)
    if spec is None:
        hint = plan.suggest(name)
        msg = f'"{name}" is not in the tracking plan'
        if hint:
            msg += f' (did you mean "{hint}"?)'
        return [Problem("unknown_event", msg)]

    props = raw.get("properties") or {}
    for pname, pspec in spec.properties.items():
        if props.get(pname) is None:  # absent and null mean the same thing
            if pspec.required:
                problems.append(Problem("missing_property", f"{pname} is required for {name}"))
            continue
        p = _check_property(props[pname], pspec)
        if p:
            problems.append(p)

    if not allow_unknown_properties:
        for extra in sorted(set(props) - set(spec.properties)):
            problems.append(Problem(
                "unexpected_property",
                f"{extra} is not in the plan for {name}; add it to the plan or stop sending it",
            ))
    return problems
