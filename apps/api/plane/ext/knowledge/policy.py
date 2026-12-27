# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The levels policy: its shape, checked the same way when it's written and when it's read."""

import uuid

MERGE = ("production", "safety_checks", "not_approved", "owner_merges")  # the L2 reasons a merge may have
ENFORCED = ("code", "agent")  # who applies a rule

# the knowledge rules the server detects: id -> (its level while there is no policy, what it covers)
RULES = {
    "free": (0, "a spec while its item is being shaped, and a design during its design session"),
    "note": (0, "facts, behaviour text, notes, sources, references and incidents; prose in a design"),
    "tighten": (0, "a new Must hold, Done or Out of scope entry in a spec"),
    "settle_done": (0, "a design's status set to settled, and nothing else, once every item that builds it is Done"),
    "item_change": (1, "a feature doc, product doc or profile change that the item's own code causes"),
    "planned": (1, "a change to a rule, decision or must hold that the approved plan or design names"),
    "feature_forward": (
        1,
        "a feature's status moving forward (planned, alpha, beta, live) that an item's code causes",
    ),
    "challenge": (1, "a challenge to a rule in a repo, project or group profile, a looser rule included"),
    "charter": (2, "the charter's rules"),
    "override": (2, "an override of a charter rule, in any doc"),
    "rule": (2, "a rule, decision or must hold that loosens or reaches beyond the item, and no approved plan names"),
    "unconfirmed": (2, "a change that contradicts an unconfirmed rule, decision or must hold"),
    "confirmed": (2, "a change to another entry the owner confirmed"),
    "feature_status": (2, "a feature's status"),
    "retire": (2, "consolidations and retirements"),
    "record": (2, "a Repo record, a doc's status or budget, and whatever no other rule names"),
    "policy": (2, "the levels policy itself"),
}
# a policy may leave these out: until it names one, the change falls under the rule it fell under before
OPTIONAL = ("settle_done", "feature_forward")
FIXED = ("override", "policy")  # an agent could loosen its own guardrails through these, so always L2


class PolicyError(ValueError):
    pass


def _keys(value, wanted, name):
    if not isinstance(value, dict) or set(value) != set(wanted):
        raise PolicyError(f"{name} takes exactly {', '.join(wanted)}")


def _texts(values, name):
    if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
        raise PolicyError(f"{name} must be a list of texts")
    if len(set(values)) != len(values):
        raise PolicyError(f"{name} names something twice")


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _rules(values, name, *more):
    if not isinstance(values, list):
        raise PolicyError(f"{name} must be a list of rules")
    for rule in values:
        _keys(rule, ("id", "text", "enforced_by", *more), f"a rule in {name}")
        if not all(isinstance(rule[key], str) and rule[key].strip() for key in ("id", "text")):
            raise PolicyError(f"a rule in {name} needs an id and a text")
        if rule["enforced_by"] not in ENFORCED:
            raise PolicyError(f"{name}: {rule['id']}: enforced_by is one of {', '.join(ENFORCED)}")
    ids = [rule["id"] for rule in values]
    if len(set(ids)) != len(ids):
        raise PolicyError(f"{name} names a rule twice")
    return set(ids)


def _has(found, wanted, name):
    missing = [rule for rule in wanted if rule not in found]
    if missing:
        raise PolicyError(f"{name} leaves out {', '.join(missing)}")


def check(policy):
    """The policy, or PolicyError saying what's wrong with it."""
    _keys(policy, ("merge", "l0", "reviewers", "knowledge"), "the policy")
    _has(_rules(policy["merge"], "merge"), MERGE, "merge")
    limits = policy["l0"]
    _keys(limits, ("repos", "paths", "max_lines", "rules"), "l0")
    _texts(limits["repos"], "l0 repos")
    _texts(limits["paths"], "l0 paths")
    if not _whole(limits["max_lines"]) or limits["max_lines"] < 0:
        raise PolicyError("l0 max_lines must be a whole number")
    _rules(limits["rules"], "l0 rules")
    _texts(policy["reviewers"], "reviewers")
    for value in policy["reviewers"]:
        try:
            known = str(uuid.UUID(value)) == value
        except ValueError:
            known = False
        if not known:
            raise PolicyError(f"reviewers: {value!r} is not a user id")
    _has(_rules(policy["knowledge"], "knowledge", "level"), [r for r in RULES if r not in OPTIONAL], "knowledge")
    for rule in policy["knowledge"]:
        if not _whole(rule["level"]) or rule["level"] not in (0, 1, 2):
            raise PolicyError(f"knowledge: {rule['id']}: a level is 0, 1 or 2")
        if rule["id"] in FIXED and rule["level"] != 2:
            raise PolicyError(f"knowledge: {rule['id']} is always level 2")
        if rule["id"] not in RULES and rule["enforced_by"] == "code":
            raise PolicyError(f"knowledge: no code enforces {rule['id']}")
    return policy
