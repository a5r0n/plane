# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Who the owner and Tower are. Only the step-effects file says so, and everyone it doesn't name is an agent."""

import os
import uuid

from plane.ext.effects import config


class IdentityError(Exception):
    """The config can't say who the owner is, so nobody counts as the owner."""


def _ids(values, name):
    try:
        return frozenset(str(uuid.UUID(value)) for value in values)
    except (AttributeError, TypeError, ValueError):
        raise IdentityError(f"{name} must hold user ids") from None


def _load():
    path = os.environ.get(config.ENV, "").strip()
    if not path:
        raise IdentityError(f"{config.ENV} isn't set")
    try:
        data = config._read(path)
    except (OSError, ValueError) as exc:
        raise IdentityError(f"the identity config can't be read: {exc}") from None
    if not isinstance(data.get("owners"), list) or not data["owners"]:
        raise IdentityError("the identity config names no owners")
    owners = _ids(data["owners"], "owners")
    tower = _ids([data["tower"]], "tower") if data.get("tower") is not None else frozenset()
    agents = tower | _ids(data.get("roles", {}).values(), "roles")
    if owners & agents:
        raise IdentityError("the identity config names one account as an owner and an agent")
    return owners, tower


def owners():
    """The owner accounts' ids; IdentityError when the config can't be trusted."""
    return _load()[0]


def tower():
    """Tower's account id, or None when the config names none; IdentityError as above."""
    return next(iter(_load()[1]), None)


def is_owner(user_id):
    """False for everyone when the config can't be read."""
    try:
        return str(user_id) in owners()
    except IdentityError:
        return False


def readable():
    """Whether the config says who the owner is; nothing applies by itself while it doesn't."""
    try:
        return bool(owners())
    except IdentityError:
        return False
