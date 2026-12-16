# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Fork migrations only add: nothing they run touches an upstream table, or takes away one of ours."""

import re

import pytest
from django.db import connection, migrations, models
from django.db.migrations.loader import MigrationLoader
from django.test import override_settings

pytestmark = pytest.mark.django_db
OURS = "squadron_ext_"
TABLE = re.compile(
    r"\b(?:(?:ALTER|DROP|CREATE|TRUNCATE) TABLE(?: IF (?:NOT )?EXISTS)?(?: ONLY)?|UPDATE|INSERT INTO|DELETE FROM"
    r'|INDEX(?: CONCURRENTLY)?(?: IF NOT EXISTS)? "?\w+"? ON(?: ONLY)?|COMMENT ON (?:TABLE|COLUMN)|LOCK TABLE)'
    r' "?(\w+)"?',
    re.IGNORECASE,
)
TAKES_AWAY = re.compile(r"\b(DROP TABLE|DROP COLUMN|RENAME|DROP INDEX|DROP CONSTRAINT|TRUNCATE)\b", re.IGNORECASE)
SAFE_SQL = re.compile(r"^(CREATE TABLE|CREATE (UNIQUE )?INDEX|ALTER TABLE|COMMENT ON|SET CONSTRAINTS)\b", re.IGNORECASE)


def problems(migration, state):
    """What a migration does beyond adding to our own tables."""
    found = [
        f"{type(op).__name__} runs code this test can't read"
        for op in migration.operations
        if isinstance(op, migrations.RunPython)
    ]
    with connection.schema_editor(collect_sql=True, atomic=False) as editor:
        migration.apply(state, editor, collect_sql=True)
    for sql in editor.collected_sql:
        if sql.startswith("--") or not sql.strip(" ;"):
            continue
        tables = TABLE.findall(sql)
        if not SAFE_SQL.match(sql) or (not tables and not sql.startswith("SET CONSTRAINTS")):
            found.append(f"not a plain addition: {sql}")
        elif any(not table.startswith(OURS) for table in tables):
            found.append(f"touches an upstream table: {sql}")
        elif TAKES_AWAY.search(sql):
            found.append(f"takes something away: {sql}")
    return found


@pytest.fixture(scope="module")
def loader():
    with override_settings(MIGRATION_MODULES={}):  # pytest's --nomigrations hides them
        return MigrationLoader(None)


def ours(loader):
    return sorted(name for app, name in loader.disk_migrations if app == "squadron_ext")


def state_before(loader, name):
    return loader.project_state(("squadron_ext", name), at_end=False)


def test_every_fork_migration_only_adds(loader):
    names = ours(loader)
    assert names[0].startswith("0001") and len(names) >= 7
    found = {name: problems(loader.disk_migrations["squadron_ext", name], state_before(loader, name)) for name in names}
    assert {name: wrong for name, wrong in found.items() if wrong} == {}


class RunAs(migrations.operations.base.Operation):
    """Run an operation as another app's migration would."""

    def __init__(self, app_label, operation):
        self.app_label, self.operation = app_label, operation

    def state_forwards(self, app_label, state):
        self.operation.state_forwards(self.app_label, state)

    def database_forwards(self, app_label, editor, before, after):
        self.operation.database_forwards(self.app_label, editor, before, after)


@pytest.mark.parametrize(
    "operation",
    [
        RunAs("db", migrations.AddField("issue", "ours", models.TextField(null=True))),
        RunAs("db", migrations.RemoveField("issue", "point")),
        RunAs("db", migrations.AlterField("issue", "name", models.TextField())),
        RunAs("db", migrations.DeleteModel("IssueVote")),
        RunAs("db", migrations.AddIndex("issue", models.Index(fields=["name"], name="ours_issue_name"))),
        migrations.RunSQL('ALTER TABLE "issues" DROP COLUMN "point"'),
        migrations.RunSQL("ALTER TABLE issues ADD COLUMN x int"),
        migrations.RunSQL("UPDATE issues SET point = 1"),
        migrations.RunSQL("DROP VIEW something"),
        migrations.RunPython(migrations.RunPython.noop),
        migrations.DeleteModel("PushSettings"),
        migrations.RemoveField("workitemstep", "note"),
        migrations.RenameField("workitemstep", "note", "remark"),
    ],
    ids=lambda op: type(getattr(op, "operation", op)).__name__,
)
def test_the_check_catches(loader, operation):
    last = ours(loader)[-1]
    state = loader.project_state(("squadron_ext", last))
    migration = migrations.Migration("9999_bad", "squadron_ext")
    migration.operations = [operation]
    assert problems(migration, state)
