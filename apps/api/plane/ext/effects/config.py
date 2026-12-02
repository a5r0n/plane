# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Effect defaults: the packaged defaults.json, its top-level keys overridden by SQUADRON_STEP_EFFECTS."""

import json
import logging
import os
from functools import lru_cache
from pathlib import Path

log = logging.getLogger("plane.ext.effects")

DEFAULT = Path(__file__).with_name("defaults.json")
ENV = "SQUADRON_STEP_EFFECTS"
LINES = ("actions", "on done", "on failed")
ROLES = ("pilot", "wingman")  # template roles set here; owner is the project lead


class ConfigError(ValueError):
    pass


def _check(data, path):
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected an object")
    if "people" in data and (
        not isinstance(data["people"], list) or not all(isinstance(p, str) for p in data["people"])
    ):
        raise ConfigError(f"{path}: people must be a list of user ids")
    if "hold" in data and (not isinstance(data["hold"], list) or not all(isinstance(h, str) for h in data["hold"])):
        raise ConfigError(f"{path}: hold must be a list of state names")
    roles = data.get("roles", {})
    if (
        not isinstance(roles, dict)
        or not set(roles) <= set(ROLES)
        or not all(isinstance(r, str) for r in roles.values())
    ):
        raise ConfigError(f"{path}: roles maps {', '.join(ROLES)} to user ids")
    hops = data.get("max_hops", 0)
    if isinstance(hops, bool) or not isinstance(hops, int) or hops < 0:
        raise ConfigError(f"{path}: max_hops must be a whole number")
    marks = data.get("blocks", {"blocked": "", "unblocked": ""})
    if (
        not isinstance(marks, dict)
        or set(marks) != {"blocked", "unblocked"}
        or not all(isinstance(v, str) for v in marks.values())
    ):
        raise ConfigError(f"{path}: blocks maps blocked and unblocked to state names")
    person = data.get("person", {})
    if not isinstance(person, dict) or not set(person) <= set(LINES):
        raise ConfigError(f"{path}: person takes {', '.join(LINES)}")
    if not all(isinstance(v, str) for v in person.values()):
        raise ConfigError(f"{path}: person lines must be text")
    from plane.ext.effects import core  # the lines are checked like a step's own

    try:
        core.parse_lines(person)
    except core.EffectError as exc:
        raise ConfigError(f"{path}: person: {exc}") from None
    return data


@lru_cache(maxsize=8)
def _load(path, mtime):
    with open(path) as handle:
        return _check(json.load(handle), path)


def _read(path):
    return _load(str(path), os.stat(path).st_mtime)


def settings():
    """people, roles, hold, max_hops and person lines; a bad override file is logged and left out."""
    found = dict(_read(DEFAULT))
    extra = os.environ.get(ENV, "").strip()
    if extra:
        try:
            found.update(_read(extra))
        except (OSError, ValueError) as exc:
            log.error("step effects from %s ignored: %s", extra, exc)
    return found
