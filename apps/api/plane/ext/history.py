# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The web app's item history, with each activity row's provenance (never its token)."""

from plane.app.views.issue.activity import IssueActivityEndpoint
from plane.ext.models import ActivityProvenance


def add_provenance(rows):
    """Set `provenance` on every activity row (a dict with `verb`): {channel, session, agent} or None."""
    rows = [row for row in rows if isinstance(row, dict) and "verb" in row]
    found = {
        str(p["activity_id"]): {
            "channel": p["channel"],
            "session": p["client_session"] or None,
            "agent": p["client_agent"] or None,
        }
        for p in ActivityProvenance.objects.filter(activity_id__in=[row["id"] for row in rows]).values(
            "activity_id", "channel", "client_session", "client_agent"
        )
    }
    for row in rows:
        row["provenance"] = found.get(str(row["id"]))


class HistoryEndpoint(IssueActivityEndpoint):
    def get(self, request, slug, project_id, issue_id):
        response = super().get(request, slug=slug, project_id=project_id, issue_id=issue_id)
        if response.status_code == 200 and isinstance(getattr(response, "data", None), list):
            add_provenance(response.data)
        return response
