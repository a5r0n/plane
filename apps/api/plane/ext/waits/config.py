# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Configured wait types: the packaged types.json, extended or overridden by SQUADRON_WAIT_TYPES."""

import json
import logging
import os
from functools import lru_cache
from pathlib import Path

log = logging.getLogger("plane.ext.waits")

DEFAULT = Path(__file__).with_name("types.json")
ENV = "SQUADRON_WAIT_TYPES"
OUTCOMES = ("done", "failed", "reset")


class ConfigError(ValueError):
    pass


def _check(name, spec):
    if not isinstance(spec, dict) or not isinstance(spec.get("field"), str) or not spec["field"]:
        raise ConfigError(f"wait type {name!r} needs a field")
    params = spec.get("params", [])
    if not isinstance(params, list) or not all(isinstance(p, str) for p in params):
        raise ConfigError(f"wait type {name!r}: params must be a list of names")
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
    return {**spec, "params": params}


@lru_cache(maxsize=8)
def _load(path, mtime):
    with open(path) as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected an object of wait types")
    return {name: _check(name, spec) for name, spec in data.items()}


def _read(path):
    return _load(str(path), os.stat(path).st_mtime)


def types():
    """{name: spec} for every configured type; a bad override file is logged and left out."""
    found = dict(_read(DEFAULT))
    extra = os.environ.get(ENV, "").strip()
    if extra:
        try:
            found.update(_read(extra))
        except (OSError, ValueError) as exc:
            log.error("wait types from %s ignored: %s", extra, exc)
    return found
