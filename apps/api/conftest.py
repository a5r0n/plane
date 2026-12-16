# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import os

import pytest


# squadron: workers run tests in varying order, so none may see what another left in Redis
@pytest.fixture(autouse=True)
def _clean_worker_redis():
    """Empty the worker's own Redis database before each test; a run without workers is left alone."""
    if os.environ.get("PYTEST_XDIST_WORKER"):
        from plane.settings.redis import redis_instance

        client = redis_instance()
        if client.connection_pool.connection_kwargs.get("db"):  # over TLS it ignores the URL's database and uses 0
            client.flushdb()
