# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""`fields=spec,readiness,foldback` on the v1 work item reads: each item's spec, as the doc read shows it, whether
it's ready to work on, and what it learned that no doc records yet."""

from rest_framework import status

from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.foldback import foldback
from plane.ext.knowledge.readiness import readiness
from plane.ext.knowledge.views import docs_data
from plane.utils.core import set_use_read_replica


def _specs(reader, pks):
    return {str(data["anchor"]["id"]): data for data in docs_data(reader, reader.specs(pks))}


def _readiness(reader, pks):
    return {str(pk): data for pk, data in readiness(reader, pks).items()}


def _foldback(reader, pks):
    return {str(pk): data for pk, data in foldback(reader, pks).items()}


FIELDS = {"spec": _specs, "readiness": _readiness, "foldback": _foldback}  # each gives {item id: its value}


class KnowledgeFieldsMixin:
    """Only when asked for. The other fields go on to the classes after this one."""

    def get(self, request, *args, **kwargs):
        asked = [field for field in request.GET.get("fields", "").split(",") if field]
        ours = [field for field in asked if field in FIELDS]
        if not ours:
            return super().get(request, *args, **kwargs)
        set_use_read_replica(False)  # a missing spec is created here, and a replica could lag behind that
        rest = [field for field in asked if field not in FIELDS]
        query = request._request.GET.copy()
        query["fields"] = ",".join(rest if "id" in rest else [*rest, "id"])
        request._request.GET = query
        response = super().get(request, *args, **kwargs)
        if response.status_code != status.HTTP_200_OK or not isinstance(response.data, dict):
            return response
        items = response.data["results"] if isinstance(response.data.get("results"), list) else [response.data]
        reader = Reader(request.user, self.kwargs["slug"])
        found = {field: FIELDS[field](reader, [item["id"] for item in items]) for field in ours}
        for item in items:
            for field in ours:
                item[field] = found[field].get(str(item["id"]))
            if rest and "id" not in rest:
                item.pop("id")
        return response
