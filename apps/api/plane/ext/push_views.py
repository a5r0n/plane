# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The web app's push routes: the public key, this browser's subscription, and the user's kinds."""

from rest_framework import serializers, status
from rest_framework.response import Response

from plane.app.views.base import BaseAPIView
from plane.db.models import ProjectMember
from plane.ext.models import PushSettings, PushSubscription
from plane.ext.push import push_host, vapid


def leads_projects(user):
    """Whether the user leads a project they are still an active member of."""
    return ProjectMember.objects.filter(
        member=user, is_active=True, project__project_lead=user, project__archived_at__isnull=True
    ).exists()


class ConfigEndpoint(BaseAPIView):
    def get(self, request):
        keys = vapid()
        return Response({"enabled": keys is not None, "public_key": keys[0] if keys else None})


class SubscriptionSerializer(serializers.Serializer):
    endpoint = serializers.CharField(max_length=2048)
    keys = serializers.DictField(child=serializers.CharField(max_length=255), required=False)

    def validate_endpoint(self, value):
        if push_host(value) is None:
            raise serializers.ValidationError("Not a browser push service endpoint.")
        return value


class SubscriptionEndpoint(BaseAPIView):
    def get(self, request):
        # the caller's own endpoints, so a browser can tell whether it is registered for this user
        endpoints = PushSubscription.objects.filter(user=request.user).values_list("endpoint", flat=True)
        return Response({"endpoints": list(endpoints)})

    def post(self, request):
        body = SubscriptionSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        keys = body.validated_data.get("keys") or {}
        if not keys.get("p256dh") or not keys.get("auth"):
            return Response({"keys": ["p256dh and auth are required."]}, status=status.HTTP_400_BAD_REQUEST)
        # the endpoint names one browser: whoever registers it last owns it
        PushSubscription.objects.update_or_create(
            endpoint=body.validated_data["endpoint"],
            defaults={
                "user": request.user,
                "p256dh": keys["p256dh"],
                "auth": keys["auth"],
                "user_agent": request.META.get("HTTP_USER_AGENT", "")[:512],
            },
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    def delete(self, request):
        endpoint = request.data.get("endpoint") or request.query_params.get("endpoint")
        if not endpoint:
            return Response({"endpoint": ["This field is required."]}, status=status.HTTP_400_BAD_REQUEST)
        PushSubscription.objects.filter(user=request.user, endpoint=endpoint).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class SettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = PushSettings
        fields = ["needs_you", "finished", "lead_finished"]


class SettingsEndpoint(BaseAPIView):
    def get(self, request):
        row = PushSettings.objects.filter(user=request.user).first() or PushSettings(user=request.user)
        return Response({**SettingsSerializer(row).data, "leads_projects": leads_projects(request.user)})

    def patch(self, request):
        row, _ = PushSettings.objects.get_or_create(user=request.user)
        body = SettingsSerializer(row, data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        body.save()
        return Response({**body.data, "leads_projects": leads_projects(request.user)})
