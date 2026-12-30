# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.ext.activity import ActivityDetailAPIEndpoint, ActivityListAPIEndpoint
from plane.ext.epics.urls import epic_patterns
from plane.ext.feed import WorkspaceActivityFeedEndpoint
from plane.ext.github.views import webhook as github_webhook
from plane.ext.history import HistoryEndpoint
from plane.ext.knowledge.browse import IndexEndpoint, InboxEndpoint, PageEndpoint
from plane.ext.knowledge.confirm_views import (
    CitedByEndpoint,
    ConfirmEndpoint,
    LocalMarkEndpoint,
    SessionCitedByEndpoint,
    SessionConfirmEndpoint,
    SessionLocalMarkEndpoint,
    SessionUnconfirmEndpoint,
    UnconfirmEndpoint,
)
from plane.ext.knowledge.context import ContextEndpoint, SessionContextEndpoint
from plane.ext.knowledge.features_panel import FeaturesPanelEndpoint
from plane.ext.knowledge.foldback_views import (
    FoldbackMarkEndpoint,
    SessionFoldbackEndpoint,
    SessionFoldbackMarkEndpoint,
)
from plane.ext.knowledge.panel import SpecPanelEndpoint
from plane.ext.knowledge.readiness import SessionReadinessEndpoint
from plane.ext.knowledge.views import (
    DocEndpoint,
    EntryEndpoint,
    LevelsEndpoint,
    SessionDocEndpoint,
    SessionEntryEndpoint,
    SessionLevelsEndpoint,
)
from plane.ext.knowledge.revision_views import (
    DecideEndpoint,
    RevisionDetailEndpoint,
    RevisionEndpoint,
    SessionDecideEndpoint,
    SessionRevisionDetailEndpoint,
    SessionRevisionEndpoint,
)
from plane.ext.pages import ProjectPageAPIEndpoint
from plane.ext.properties import (
    ItemCustomFieldsEndpoint,
    PropertyDetailEndpoint,
    PropertyListCreateEndpoint,
    SessionPropertyDetailEndpoint,
    SessionPropertyListCreateEndpoint,
)
from plane.ext.push_views import ConfigEndpoint, SettingsEndpoint, SubscriptionEndpoint
from plane.ext.relations import (
    SessionRelationViewSet,
    WorkItemRelationListCreateEndpoint,
    WorkItemRelationRemoveEndpoint,
)
from plane.ext.search import WorkItemSearchEndpoint
from plane.ext.steps import (
    SessionStepDetailEndpoint,
    SessionStepListCreateEndpoint,
    SessionStepReorderEndpoint,
    SessionStepSetPathEndpoint,
    StepDetailEndpoint,
    StepListCreateEndpoint,
    StepReorderEndpoint,
    StepSetPathEndpoint,
    WorkItemByIdentifierAPIEndpoint,
    WorkItemDetailAPIEndpoint,
)
from plane.ext.templates import (
    SessionStepApplyTemplateEndpoint,
    SessionTemplateDetailEndpoint,
    SessionTemplateListCreateEndpoint,
    StepApplyTemplateEndpoint,
    TemplateDetailEndpoint,
    TemplateListCreateEndpoint,
)
from plane.ext.work_items import WorkItemListCreateAPIEndpoint

PROJECT = "v1/workspaces/<str:slug>/projects/<uuid:project_id>/"
KNOWLEDGE = "workspaces/<str:slug>/knowledge/"
SESSION_PROJECT = "workspaces/<str:slug>/projects/<uuid:project_id>/"
PAGES = PROJECT + "pages/"
ITEMS = ("work-items", "issues")


def step_patterns():
    """Steps and activities under both v1 item prefixes, the item reads that can return them, and the session twins."""
    for items in ITEMS:
        item = f"{PROJECT}{items}/<uuid:issue_id>/"
        steps = item + "steps/"
        yield path(item + "activities/", ActivityListAPIEndpoint.as_view(), name=f"squadron-{items}-activities")
        yield path(
            item + "activities/<uuid:pk>/", ActivityDetailAPIEndpoint.as_view(), name=f"squadron-{items}-activity"
        )
        yield path(steps, StepListCreateEndpoint.as_view(), name=f"squadron-{items}-steps")
        yield path(steps + "set-path/", StepSetPathEndpoint.as_view(), name=f"squadron-{items}-steps-set-path")
        yield path(steps + "reorder/", StepReorderEndpoint.as_view(), name=f"squadron-{items}-steps-reorder")
        yield path(
            steps + "apply-template/",
            StepApplyTemplateEndpoint.as_view(),
            name=f"squadron-{items}-steps-apply-template",
        )
        yield path(steps + "<uuid:step_id>/", StepDetailEndpoint.as_view(), name=f"squadron-{items}-step")
        yield path(
            f"{PROJECT}{items}/<uuid:pk>/",
            WorkItemDetailAPIEndpoint.as_view(http_method_names=["get", "patch", "delete"]),
            name=f"squadron-{items}-detail",
        )
        yield path(
            f"v1/workspaces/<str:slug>/{items}/<str:project_identifier>-<str:issue_identifier>/",
            WorkItemByIdentifierAPIEndpoint.as_view(http_method_names=["get"]),
            name=f"squadron-{items}-by-identifier",
        )
    # the web app's session twins
    steps = "workspaces/<str:slug>/projects/<uuid:project_id>/issues/<uuid:issue_id>/steps/"
    yield path(steps, SessionStepListCreateEndpoint.as_view(), name="squadron-session-steps")
    yield path(steps + "set-path/", SessionStepSetPathEndpoint.as_view(), name="squadron-session-steps-set-path")
    yield path(steps + "reorder/", SessionStepReorderEndpoint.as_view(), name="squadron-session-steps-reorder")
    yield path(
        steps + "apply-template/",
        SessionStepApplyTemplateEndpoint.as_view(),
        name="squadron-session-steps-apply-template",
    )
    yield path(steps + "<uuid:step_id>/", SessionStepDetailEndpoint.as_view(), name="squadron-session-step")


def relation_patterns():
    """Relations with step ends, on v1 and the web app's routes."""
    relations = PROJECT + "work-items/<uuid:issue_id>/relations/"
    yield path(
        relations,
        WorkItemRelationListCreateEndpoint.as_view(http_method_names=["get", "post"]),
        name="squadron-work-item-relations",
    )
    yield path(
        relations + "remove/",
        WorkItemRelationRemoveEndpoint.as_view({"post": "remove_relation"}),
        name="squadron-work-item-relation-remove",
    )
    item = SESSION_PROJECT + "issues/<uuid:issue_id>/"
    yield path(
        item + "issue-relation/",
        SessionRelationViewSet.as_view({"get": "list", "post": "create"}),
        name="squadron-session-relations",
    )
    yield path(
        item + "remove-relation/",
        SessionRelationViewSet.as_view({"post": "remove_relation"}),
        name="squadron-session-relation-remove",
    )


urlpatterns = [
    path("github/webhook/", github_webhook, name="squadron-github-webhook"),
    path(SESSION_PROJECT + "issues/<uuid:issue_id>/history/", HistoryEndpoint.as_view(), name="squadron-history"),
    *(
        path(
            PROJECT + tail,
            WorkItemListCreateAPIEndpoint.as_view(http_method_names=["get", "post"]),
            name=f"squadron-{tail.strip('/')}-list",
        )
        for tail in ("work-items/", "issues/")
    ),
    path(PAGES, ProjectPageAPIEndpoint.as_view({"get": "list", "post": "create"}), name="squadron-project-pages"),
    path(
        PAGES + "<uuid:page_id>/",
        ProjectPageAPIEndpoint.as_view(
            {"get": "retrieve", "put": "update", "patch": "partial_update", "delete": "destroy"}
        ),
        name="squadron-project-page",
    ),
    path(
        PAGES + "<uuid:page_id>/archive/",
        ProjectPageAPIEndpoint.as_view({"post": "archive", "delete": "unarchive"}),
        name="squadron-project-page-archive",
    ),
    path(
        "v1/workspaces/<str:slug>/activities/",
        WorkspaceActivityFeedEndpoint.as_view(http_method_names=["get"]),
        name="squadron-workspace-activities",
    ),
    path(
        "v1/workspaces/<str:slug>/work-items/search/",
        WorkItemSearchEndpoint.as_view(http_method_names=["get"]),
        name="squadron-work-item-search",
    ),
    path(
        "v1/workspaces/<str:slug>/issues/search/",
        WorkItemSearchEndpoint.as_view(http_method_names=["get"]),
        name="squadron-issue-search",
    ),
    *relation_patterns(),
    *step_patterns(),
    path(
        PROJECT + "properties/",
        PropertyListCreateEndpoint.as_view(http_method_names=["get", "post"]),
        name="squadron-properties",
    ),
    path(
        PROJECT + "properties/<uuid:property_id>/",
        PropertyDetailEndpoint.as_view(http_method_names=["get", "patch", "delete"]),
        name="squadron-property",
    ),
    path(
        PROJECT + "step-templates/",
        TemplateListCreateEndpoint.as_view(http_method_names=["get", "post"]),
        name="squadron-step-templates",
    ),
    path(
        PROJECT + "step-templates/<uuid:template_id>/",
        TemplateDetailEndpoint.as_view(http_method_names=["get", "patch", "delete"]),
        name="squadron-step-template",
    ),
    # the web app's session twins
    path(
        SESSION_PROJECT + "step-templates/",
        SessionTemplateListCreateEndpoint.as_view(http_method_names=["get", "post"]),
        name="squadron-session-step-templates",
    ),
    path(
        SESSION_PROJECT + "step-templates/<uuid:template_id>/",
        SessionTemplateDetailEndpoint.as_view(http_method_names=["get", "patch", "delete"]),
        name="squadron-session-step-template",
    ),
    path(
        SESSION_PROJECT + "properties/",
        SessionPropertyListCreateEndpoint.as_view(http_method_names=["get", "post"]),
        name="squadron-session-properties",
    ),
    path(
        SESSION_PROJECT + "properties/<uuid:property_id>/",
        SessionPropertyDetailEndpoint.as_view(http_method_names=["get", "patch", "delete"]),
        name="squadron-session-property",
    ),
    path(
        SESSION_PROJECT + "issues/<uuid:issue_id>/custom-fields/",
        ItemCustomFieldsEndpoint.as_view(http_method_names=["get", "patch"]),
        name="squadron-session-custom-fields",
    ),
    path(
        SESSION_PROJECT + "issues/<uuid:issue_id>/readiness/",
        SessionReadinessEndpoint.as_view(),
        name="squadron-session-readiness",
    ),
    path(
        SESSION_PROJECT + "issues/<uuid:issue_id>/spec-panel/",
        SpecPanelEndpoint.as_view(),
        name="squadron-session-spec-panel",
    ),
    path(
        SESSION_PROJECT + "issues/<uuid:issue_id>/features-panel/",
        FeaturesPanelEndpoint.as_view(),
        name="squadron-session-features-panel",
    ),
    path(
        SESSION_PROJECT + "issues/<uuid:issue_id>/foldback/",
        SessionFoldbackEndpoint.as_view(),
        name="squadron-session-foldback",
    ),
    path("v1/" + KNOWLEDGE + "docs/", DocEndpoint.as_view(), name="squadron-knowledge-docs"),
    path("v1/" + KNOWLEDGE + "entries/", EntryEndpoint.as_view(), name="squadron-knowledge-entries"),
    path(KNOWLEDGE + "docs/", SessionDocEndpoint.as_view(), name="squadron-session-knowledge-docs"),
    path(KNOWLEDGE + "entries/", SessionEntryEndpoint.as_view(), name="squadron-session-knowledge-entries"),
    path("v1/" + KNOWLEDGE + "levels/", LevelsEndpoint.as_view(), name="squadron-knowledge-levels"),
    path(KNOWLEDGE + "levels/", SessionLevelsEndpoint.as_view(), name="squadron-session-knowledge-levels"),
    *(
        path(prefix + KNOWLEDGE + name + "/", view.as_view(), name=f"squadron-{label}knowledge-{name}")
        for name, v1, session in (
            ("cited-by", CitedByEndpoint, SessionCitedByEndpoint),
            ("context", ContextEndpoint, SessionContextEndpoint),
            ("confirm", ConfirmEndpoint, SessionConfirmEndpoint),
            ("unconfirm", UnconfirmEndpoint, SessionUnconfirmEndpoint),
            ("local-marks", LocalMarkEndpoint, SessionLocalMarkEndpoint),
            ("foldback-marks", FoldbackMarkEndpoint, SessionFoldbackMarkEndpoint),
        )
        for prefix, label, view in (("v1/", "", v1), ("", "session-", session))
    ),
    *(
        path(prefix + KNOWLEDGE + "revisions/" + tail, view.as_view(), name=f"squadron-{name}")
        for prefix, tail, view, name in (
            ("v1/", "", RevisionEndpoint, "knowledge-revisions"),
            ("v1/", "<uuid:pk>/", RevisionDetailEndpoint, "knowledge-revision"),
            ("v1/", "<uuid:pk>/decide/", DecideEndpoint, "knowledge-revision-decide"),
            ("", "", SessionRevisionEndpoint, "session-knowledge-revisions"),
            ("", "<uuid:pk>/", SessionRevisionDetailEndpoint, "session-knowledge-revision"),
            ("", "<uuid:pk>/decide/", SessionDecideEndpoint, "session-knowledge-revision-decide"),
        )
    ),
    # the web app's knowledge pages
    path(KNOWLEDGE + "index/", IndexEndpoint.as_view(), name="squadron-session-knowledge-index"),
    path(KNOWLEDGE + "page/", PageEndpoint.as_view(), name="squadron-session-knowledge-page"),
    path(KNOWLEDGE + "inbox/", InboxEndpoint.as_view(), name="squadron-session-knowledge-inbox"),
    path("users/me/push/config/", ConfigEndpoint.as_view(http_method_names=["get"]), name="squadron-push-config"),
    path(
        "users/me/push/subscriptions/",
        SubscriptionEndpoint.as_view(http_method_names=["get", "post", "delete"]),
        name="squadron-push-subscriptions",
    ),
    path(
        "users/me/push/settings/",
        SettingsEndpoint.as_view(http_method_names=["get", "patch"]),
        name="squadron-push-settings",
    ),
]

# epic routes and list shadows resolve before ours and upstream's
urlpatterns = epic_patterns(urlpatterns) + urlpatterns
