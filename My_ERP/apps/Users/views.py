from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError as APIValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.Users.backends import FirebaseVerificationUnavailable
from apps.Users.identity import (
    ACTIVE,
    DETAILS,
    EXPIRED_TOKEN,
    IDENTITY_CONFLICT,
    INACTIVE,
    INVALID_TOKEN,
    PENDING_APPROVAL,
    PENDING_EMAIL,
    REVOKED_TOKEN,
)
from apps.Users.models import UserOnboarding, normalize_account_email
from apps.Users.permissions import HasPerm, NexaAuthPhaseMixin
from apps.Users.roles import assign_managed_role, remove_managed_role
from apps.Users.session import (
    administrator_can_revoke_sessions,
    advance_session_epoch,
    issue_access_token,
)
from apps.Users.serializers import (
    AccountStatusSerializer,
    MeSerializer,
    account_roles_payload,
    managed_group_catalog,
)

_STATUS_CODES = {
    ACTIVE: status.HTTP_200_OK,
    PENDING_EMAIL: status.HTTP_403_FORBIDDEN,
    PENDING_APPROVAL: status.HTTP_403_FORBIDDEN,
    INACTIVE: status.HTTP_403_FORBIDDEN,
    INVALID_TOKEN: status.HTTP_401_UNAUTHORIZED,
    EXPIRED_TOKEN: status.HTTP_401_UNAUTHORIZED,
    REVOKED_TOKEN: status.HTTP_401_UNAUTHORIZED,
    IDENTITY_CONFLICT: status.HTTP_409_CONFLICT,
}
_ERROR_STATUSES = {INVALID_TOKEN, EXPIRED_TOKEN, REVOKED_TOKEN}


class FirebaseLoginAPIView(APIView):
    """Exchange a Firebase ID token for a NexaERP session.

    The current frontend reads ``access`` from an HTTP 200 body and ignores
    every other field. Any non-active result below is a non-200 response with
    neither ``access`` nor ``refresh``, so that client stays signed out until
    a later chunk understands these statuses.

    HTTP 200, active account. The access token lasts five minutes and carries
    the account session epoch. No refresh token is issued::

        {"status": "active", "access": "<jwt>", "email": "<email>"}

    HTTP 403, Firebase email is not verified::

        {"status": "pending_email_verification",
         "detail": "Email verification is required before this account can be activated."}

    HTTP 403, a verified email is waiting for an approved invitation::

        {"status": "pending_approval",
         "detail": "Administrator approval is required before this account can be used."}

    HTTP 403, the account is deactivated or suspended::

        {"status": "inactive", "detail": "This account is deactivated."}

    HTTP 401, the token or its uid/email claims cannot be used::

        {"status": "invalid_token", "error": "Invalid Firebase token"}

    HTTP 401, Firebase reported the ID token expired::

        {"status": "expired_token", "error": "Firebase token has expired."}

    HTTP 401, Firebase reported the ID token revoked::

        {"status": "revoked_token", "error": "Firebase token has been revoked."}

    HTTP 409, the Firebase uid and email do not belong to one Django account::

        {"status": "identity_conflict",
         "detail": "This sign-in does not match an existing account."}

    HTTP 400, ``firebase_token`` was omitted or was not a string::

        {"error": "Firebase token is required"}

    HTTP 503, Firebase verification could not be completed::

        {"error": "Authentication service unavailable"}
    """

    permission_classes = [AllowAny]

    def post(self, request):
        firebase_token = request.data.get("firebase_token")
        if not isinstance(firebase_token, str) or not firebase_token:
            return Response(
                {"error": "Firebase token is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            authenticate(request, firebase_token=firebase_token)
        except FirebaseVerificationUnavailable:
            return Response(
                {"error": "Authentication service unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        result = getattr(request, "nexa_identity_exchange", None)
        if result is None:
            return Response(
                {"status": INVALID_TOKEN, "error": DETAILS[INVALID_TOKEN]},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        return _identity_response(result)


def _identity_response(result):
    code = _STATUS_CODES.get(result.status, status.HTTP_401_UNAUTHORIZED)
    if result.status == ACTIVE and result.user is not None and result.user.is_active:
        return Response(
            {
                "status": ACTIVE,
                "access": issue_access_token(result.user),
                "email": result.user.email,
            },
            status=code,
        )
    if result.status in _ERROR_STATUSES:
        body = {"status": result.status, "error": result.detail}
    else:
        body = {"status": result.status, "detail": result.detail}
    return Response(body, status=code)


class SessionLogoutView(APIView):
    """End every API session for the authenticated account."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        advance_session_epoch(request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class SessionRevokeView(NexaAuthPhaseMixin, APIView):
    """Advance another account's session epoch.

    An administrator who holds the permission may also target their own
    account. That only advances the epoch. Ordinary accounts use logout.
    """

    permission_classes = [HasPerm]
    required_permissions = {"POST": ("Users.revoke_user_sessions",)}

    def post(self, request, user_id):
        if not administrator_can_revoke_sessions(request.user):
            return Response(
                {"detail": "You cannot revoke sessions."},
                status=status.HTTP_403_FORBIDDEN,
            )
        target = get_object_or_404(User, pk=user_id)
        advance_session_epoch(target)
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProtectedView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({
            "message": "You are authenticated",
            "user": request.user.email
        })


class MeView(NexaAuthPhaseMixin, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(MeSerializer(request.user).data)


class AccountListView(NexaAuthPhaseMixin, generics.ListAPIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("auth.view_user",)}
    serializer_class = AccountStatusSerializer

    def get_queryset(self):
        queryset = User.objects.select_related("onboarding").order_by("pk")
        params = self.request.query_params
        email = params.get("email")
        if email not in (None, ""):
            normalized = normalize_account_email(email)
            queryset = queryset.filter(email__iexact=normalized) if normalized else queryset.none()
        active = params.get("is_active")
        if active not in (None, ""):
            lowered = active.strip().lower()
            if lowered not in ("true", "false"):
                raise APIValidationError({"is_active": "Choose true or false."})
            queryset = queryset.filter(is_active=(lowered == "true"))
        onboarding_status = params.get("onboarding_status")
        if onboarding_status not in (None, ""):
            allowed = {choice for choice, _label in UserOnboarding.State.choices}
            if onboarding_status not in allowed:
                raise APIValidationError({"onboarding_status": "Unknown account status."})
            queryset = queryset.filter(onboarding__state=onboarding_status)
        return queryset


class _AccountActionView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"POST": ("Users.change_useronboarding",)}
    action_name = ""
    method_name = ""

    def post(self, request, user_id):
        account = get_object_or_404(User.objects.select_related("onboarding"), pk=user_id)
        try:
            onboarding = account.onboarding
        except UserOnboarding.DoesNotExist:
            return Response(
                {"detail": "This account has no onboarding record."},
                status=status.HTTP_404_NOT_FOUND,
            )
        try:
            getattr(onboarding, self.method_name)(request.user)
        except PermissionDenied:
            return Response(
                {"detail": "You cannot change account onboarding."},
                status=status.HTTP_403_FORBIDDEN,
            )
        except ValidationError as exc:
            messages = getattr(exc, "messages", None) or [str(exc)]
            return Response({"detail": messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        account.refresh_from_db()
        body = AccountStatusSerializer(account).data
        body["action"] = self.action_name
        return Response(body)


class SuspendAccountView(_AccountActionView):
    action_name = "suspend"
    method_name = "suspend"


class ReactivateAccountView(_AccountActionView):
    action_name = "reactivate"
    method_name = "reactivate"


class ReturnAccountToApprovalView(_AccountActionView):
    action_name = "return_to_approval"
    method_name = "return_to_approval"


class ManagedRoleListView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Users.manage_user_roles",)}

    def get(self, request):
        return Response(managed_group_catalog())


class AccountRoleListView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Users.manage_user_roles",)}

    def get(self, request, user_id):
        account = get_object_or_404(User, pk=user_id)
        return Response(account_roles_payload(account))


class AccountRoleChangeView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {
        "PUT": ("Users.manage_user_roles",),
        "DELETE": ("Users.manage_user_roles",),
    }

    def put(self, request, user_id, group_key):
        return self._change(request, user_id, group_key, assign_managed_role, "assign")

    def delete(self, request, user_id, group_key):
        return self._change(request, user_id, group_key, remove_managed_role, "remove")

    def _change(self, request, user_id, group_key, operation, action):
        account = get_object_or_404(User, pk=user_id)
        try:
            operation(request.user, account, group_key)
        except PermissionDenied:
            return Response(
                {"detail": "You cannot change account roles."},
                status=status.HTTP_403_FORBIDDEN,
            )
        except ValidationError as exc:
            messages = getattr(exc, "messages", None) or [str(exc)]
            return Response({"detail": messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        refreshed = User.objects.get(pk=account.pk)
        return Response(account_roles_payload(refreshed, action=action))
