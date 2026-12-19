"""Load tracking_plan.yaml and check that the plan itself follows its own rules.

The collector refuses to start with a broken plan: a typo in the plan would
otherwise turn into thousands of wrongly rejected (or wrongly accepted) events.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PROPERTY_TYPES = {"string", "integer", "number", "boolean", "enum"}
EVENT_NAME_RE = re.compile(r"^[A-Z][a-z0-9]*( [A-Z][a-z0-9]*)+$")  # "Object Action", Title Case
PROPERTY_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")  # snake_case


class PlanError(ValueError):
    """The tracking plan is malformed. .problems lists every issue found."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("tracking plan is invalid:\n  - " + "\n  - ".join(problems))


@dataclass(frozen=True)
class PropertySpec:
    name: str
    type: str
    required: bool
    values: tuple[str, ...] | None = None  # enum only


@dataclass(frozen=True)
class EventSpec:
    name: str
    description: str
    properties: dict[str, PropertySpec] = field(default_factory=dict)


@dataclass(frozen=True)
class TrackingPlan:
    version: int
    events: dict[str, EventSpec]

    def suggest(self, name: str) -> str | None:
        """Closest event in the plan, so "notebook_clicked" points at "Notebook Clicked"."""
        def norm(s: str) -> str:
            return re.sub(r"[^a-z0-9]", "", s.lower())

        by_norm = {norm(n): n for n in self.events}
        if norm(name) in by_norm:
            return by_norm[norm(name)]
        match = difflib.get_close_matches(norm(name), list(by_norm), n=1, cutoff=0.75)
        return by_norm[match[0]] if match else None


def load_plan(path: str | Path) -> TrackingPlan:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    problems: list[str] = []

    if not isinstance(raw, dict):
        raise PlanError(["the file is not a YAML mapping"])
    version = raw.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        problems.append("version must be an integer")
    events_raw = raw.get("events")
    if not isinstance(events_raw, dict) or not events_raw:
        raise PlanError(problems + ["events must be a non-empty mapping"])

    events: dict[str, EventSpec] = {}
    for name, spec in events_raw.items():
        where = f'event "{name}"'
        if not isinstance(name, str) or not EVENT_NAME_RE.match(name):
            problems.append(f'{where}: name must be Title Case "Object Action", e.g. "Notebook Clicked"')
        if not isinstance(spec, dict):
            problems.append(f"{where}: must be a mapping")
            continue
        description = spec.get("description")
        if not isinstance(description, str) or not description.strip():
            problems.append(f"{where}: needs a description")
        props_raw = spec.get("properties") or {}
        if not isinstance(props_raw, dict):
            problems.append(f"{where}: properties must be a mapping")
            props_raw = {}

        props: dict[str, PropertySpec] = {}
        for pname, pspec in props_raw.items():
            pwhere = f"{where}, property {pname!r}"
            if not isinstance(pname, str) or not PROPERTY_NAME_RE.match(pname):
                problems.append(f"{pwhere}: name must be snake_case")
            if not isinstance(pspec, dict):
                problems.append(f"{pwhere}: must be a mapping")
                continue
            ptype = pspec.get("type")
            if ptype not in PROPERTY_TYPES:
                problems.append(f"{pwhere}: type must be one of {sorted(PROPERTY_TYPES)}")
                continue
            required = pspec.get("required")
            if not isinstance(required, bool):
                problems.append(f"{pwhere}: required must be true or false")
                required = True
            values = None
            if ptype == "enum":
                vals = pspec.get("values")
                if not isinstance(vals, list) or not vals or not all(isinstance(v, str) for v in vals):
                    problems.append(f"{pwhere}: enum needs a non-empty list of string values")
                    continue
                values = tuple(vals)
            props[pname] = PropertySpec(pname, ptype, required, values)

        events[name] = EventSpec(name, description or "", props)

    if problems:
        raise PlanError(problems)
    return TrackingPlan(version=version, events=events)
