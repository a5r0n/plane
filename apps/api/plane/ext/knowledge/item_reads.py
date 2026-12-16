# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""`fields=spec` on the v1 work item reads: each item's spec, as the doc read shows it."""

from rest_framework import status

from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.views import docs_data
from plane.utils.core import set_use_read_replica

FIELD = "spec"


class SpecFieldMixin:
    """Only when asked for. The other fields go on to the classes after this one."""

    def get(self, request, *args, **kwargs):
        asked = [field for field in request.GET.get("fields", "").split(",") if field]
        if FIELD not in asked:
            return super().get(request, *args, **kwargs)
        set_use_read_replica(False)  # a missing spec is created here, and a replica could lag behind that
        rest = [field for field in asked if field != FIELD]
        query = request._request.GET.copy()
        query["fields"] = ",".join(rest if "id" in rest else [*rest, "id"])
        request._request.GET = query
        response = super().get(request, *args, **kwargs)
        if response.status_code != status.HTTP_200_OK or not isinstance(response.data, dict):
            return response
        items = response.data["results"] if isinstance(response.data.get("results"), list) else [response.data]
        reader = Reader(request.user, self.kwargs["slug"])
        docs = reader.specs([item["id"] for item in items])
        found = {str(data["anchor"]["id"]): data for data in docs_data(reader, docs)}
        for item in items:
            item[FIELD] = found.get(str(item["id"]))
            if rest and "id" not in rest:
                item.pop("id")
        return response
