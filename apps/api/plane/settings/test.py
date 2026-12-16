# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Test Settings"""

import os

# squadron: each pytest-xdist worker gets its own Redis database, from 1 up: conftest.py empties it
if os.environ.get("PYTEST_XDIST_WORKER") and os.environ.get("REDIS_URL"):
    _db = int(os.environ["PYTEST_XDIST_WORKER"].removeprefix("gw")) + 1  # 0 is the default one
    os.environ["REDIS_URL"] = f"{os.environ['REDIS_URL'].rstrip('/')}/{_db}"

from .common import *  # noqa

DEBUG = True

# Send it in a dummy outbox
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

INSTALLED_APPS.append(  # noqa
    "plane.tests"
)

# squadron: the default hasher is slow by design, and nearly every test creates a user
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
