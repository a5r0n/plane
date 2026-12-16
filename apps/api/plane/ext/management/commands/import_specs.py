# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Copy the specs in open items' descriptions into their spec docs. See FORK.md, Knowledge."""

from django.core.management.base import BaseCommand, CommandError

from plane.db.models import Project, User
from plane.ext.knowledge.importing import import_spec, open_items


class Command(BaseCommand):
    help = "Copy Goal, Behaviour, Must hold, Out of scope and Done from open items' descriptions into their specs."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True, help="the workspace's slug")
        parser.add_argument("--project", required=True, action="append", help="a project's identifier; repeatable")
        parser.add_argument("--as", dest="email", required=True, help="the email of the member who writes the specs")
        parser.add_argument("--dry-run", action="store_true", help="do the same work, then undo it")

    def handle(self, *args, **options):
        user = User.objects.filter(email=options["email"], is_active=True).first()
        if user is None:
            raise CommandError(f"no active user {options['email']}")
        projects = []
        for identifier in dict.fromkeys(options["project"]):
            project = Project.objects.filter(workspace__slug=options["workspace"], identifier=identifier).first()
            if project is None:
                raise CommandError(f"no project {identifier} in {options['workspace']}")
            projects.append(project)
        if options["dry_run"]:
            self.stdout.write("Dry run: nothing is kept.")
        failed = sum(self.project(project, user, options["dry_run"]) for project in projects)
        if failed:
            raise CommandError(f"{failed} items failed and are unchanged")

    def project(self, project, user, dry_run):
        """Import a project's open items; returns how many failed."""
        counts = {"copied": 0, "skipped": 0, "failed": 0}
        for issue in open_items(project.workspace, project):
            report = import_spec(issue, user, dry_run)
            if report.failed:
                outcome, said = "failed", f"FAILED: {report.failed}"
            elif report.skipped:
                outcome, said = "skipped", f"skipped: {report.skipped}"
            else:
                outcome, said = "copied", ", ".join(f"{name} {count}" for name, count in report.copied.items())
                if report.baselined:
                    said += " (baselined: already started)"
            counts[outcome] += 1
            self.stdout.write(f"{project.identifier}-{issue.sequence_id} {issue.name}")
            for line in [said, *report.notes]:
                self.stdout.write(f"    {line}")
        summary = ", ".join(f"{count} {name}" for name, count in counts.items())
        self.stdout.write(f"{project.identifier}: {sum(counts.values())} open items: {summary}")
        return counts["failed"]
