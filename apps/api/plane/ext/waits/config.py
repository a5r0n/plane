# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Configured wait types: the packaged types.json, extended or overridden by SQUADRON_WAIT_TYPES."""

import json
import logging
import os
import re
import string
from functools import lru_cache
from pathlib import Path

log = logging.getLogger("plane.ext.waits")

DEFAULT = Path(__file__).with_name("types.json")
ENV = "SQUADRON_WAIT_TYPES"
OUTCOMES = ("done", "failed", "reset")
LINES = ("wait", "ends")  # the line a type goes on; "wait" unless its spec says otherwise


class ConfigError(ValueError):
    pass


class Blank(string.Formatter):
    """Formats a note template; a key the row lacks is blank."""

    def get_value(self, key, args, kwargs):
        return kwargs.get(key, "") if isinstance(key, str) else ""


def _check(name, spec):
    if not isinstance(spec, dict) or not isinstance(spec.get("field"), str) or not spec["field"]:
        raise ConfigError(f"wait type {name!r} needs a field")
    line = spec.get("line", "wait")
    if line not in LINES:
        raise ConfigError(f"wait type {name!r}: line must be {' or '.join(LINES)}")
    if line == "ends" and any(key in spec for key in ("failed", "reset", "same")):
        raise ConfigError(f"wait type {name!r}: an ends type can only finish a step as done")
    params = spec.get("params", [])
    if not isinstance(params, list) or not all(isinstance(p, str) for p in params):
        raise ConfigError(f"wait type {name!r}: params must be a list of names")
    optional = spec.get("optional", [])
    if not isinstance(optional, list) or not all(isinstance(p, str) for p in optional):
        raise ConfigError(f"wait type {name!r}: optional must be a list of names")
    if "since" in spec and (spec["since"] not in params + optional or not spec.get("same")):
        raise ConfigError(f"wait type {name!r}: since must name a parameter, and needs same")
    if not any(outcome in spec for outcome in ("done", "failed")):
        raise ConfigError(f"wait type {name!r} needs a done or failed matcher")
    for outcome in OUTCOMES:
        matcher = spec.get(outcome)
        if matcher is None:
            continue
        if not isinstance(matcher, dict) or not isinstance(matcher.get("verb"), str):
            raise ConfigError(f"wait type {name!r}: {outcome} needs a verb")
        if not isinstance(matcher.get("json", {}), dict):
            raise ConfigError(f"wait type {name!r}: {outcome}.json must be an object")
        if "note" in matcher:
            try:
                Blank().format(str(matcher["note"]))
            except Exception as exc:
                raise ConfigError(f"wait type {name!r}: {outcome}.note: {exc}") from None
    match = spec.get("match", {})
    if not isinstance(match, dict) or not set(match) <= set(params + optional):
        raise ConfigError(f"wait type {name!r}: match must map its params to patterns")
    for key, pattern in match.items():
        try:
            re.compile(pattern)
        except (re.error, TypeError) as exc:
            raise ConfigError(f"wait type {name!r}: match.{key}: {exc}") from None
    return {**spec, "line": line, "params": params, "optional": optional, "match": match}


@lru_cache(maxsize=8)
def _load(path, mtime):
    with open(path) as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected an object of wait types")
    return {str(name).lower(): _check(name, spec) for name, spec in data.items()}


def _read(path):
    return _load(str(path), os.stat(path).st_mtime)


def types(line="wait"):
    """{name: spec} for every configured type of this line; a bad override file is logged and left out."""

    def of_line(found):
        return {name: spec for name, spec in found.items() if spec["line"] == line}

    found = of_line(_read(DEFAULT))
    extra = os.environ.get(ENV, "").strip()
    if extra:
        try:
            found.update(of_line(_read(extra)))
        except (OSError, ValueError) as exc:
            log.error("wait types from %s ignored: %s", extra, exc)
    return found
