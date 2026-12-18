from django.urls import path
from apps.Users.views import (
    AccountListView,
    AccountRoleChangeView,
    AccountRoleListView,
    FirebaseLoginAPIView,
    ManagedRoleListView,
    MeView,
    ProtectedView,
    SessionLogoutView,
    SessionRevokeView,
    ReactivateAccountView,
    ReturnAccountToApprovalView,
    SuspendAccountView,
)

urlpatterns = [
    path("firebase-login/", FirebaseLoginAPIView.as_view(), name="firebase-login"),
    path("protected/", ProtectedView.as_view(), name="protected"),
    path("me/", MeView.as_view(), name="me"),
    path("sessions/logout/", SessionLogoutView.as_view(), name="session-logout"),
    path(
        "accounts/<int:user_id>/sessions/revoke/",
        SessionRevokeView.as_view(),
        name="session-revoke",
    ),
    path("accounts/", AccountListView.as_view(), name="account-list"),
    path("accounts/<int:user_id>/suspend/", SuspendAccountView.as_view(), name="account-suspend"),
    path("accounts/<int:user_id>/reactivate/", ReactivateAccountView.as_view(), name="account-reactivate"),
    path(
        "accounts/<int:user_id>/return-to-approval/",
        ReturnAccountToApprovalView.as_view(),
        name="account-return-to-approval",
    ),
    path("roles/", ManagedRoleListView.as_view(), name="role-list"),
    path("accounts/<int:user_id>/roles/", AccountRoleListView.as_view(), name="account-roles"),
    path(
        "accounts/<int:user_id>/roles/<str:group_key>/",
        AccountRoleChangeView.as_view(),
        name="account-role",
    ),
]