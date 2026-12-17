# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The E2E stack's only celery worker: runs GitHub deliveries; every other task does nothing."""

import os
from pathlib import Path

from celery.signals import task_prerun
from plane.celery import app

KEEP = "plane.ext.github.tasks.github_delivery"
REPOS = Path("/e2e-config/github-repos")  # written by the suite once its project exists

app.loader.import_default_modules()
app.finalize()
assert KEEP in app.tasks
for name, task in app.tasks.items():
    if name != KEEP:
        task.run = lambda *args, **kwargs: None


@task_prerun.connect
def read_repos(**_):
    os.environ["GITHUB_WEBHOOK_REPOS"] = REPOS.read_text()
