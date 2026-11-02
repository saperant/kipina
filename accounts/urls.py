from django.contrib.auth import views as auth_views
from django.urls import path

from . import views
from .throttle import throttled

app_name = "accounts"

kw = views.urls_kwargs

urlpatterns = [
    path(
        "login/",
        throttled("login", "username")(auth_views.LoginView.as_view(**kw["login"])),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("signup/", views.signup, name="signup"),
    path("invitation/<str:token>/", views.invitation, name="invitation"),
    path("profile/", views.profile, name="profile"),
    path(
        "password/change/",
        auth_views.PasswordChangeView.as_view(**kw["password_change"]),
        name="password_change",
    ),
    path(
        "password/change/done/",
        auth_views.PasswordChangeDoneView.as_view(**kw["password_change_done"]),
        name="password_change_done",
    ),
    path("password/reset/", views.PasswordResetView.as_view(), name="password_reset"),
    path(
        "password/reset/sent/",
        auth_views.PasswordResetDoneView.as_view(**kw["password_reset_done"]),
        name="password_reset_done",
    ),
    path(
        "password/reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(**kw["password_reset_confirm"]),
        name="password_reset_confirm",
    ),
    path(
        "password/reset/complete/",
        auth_views.PasswordResetCompleteView.as_view(**kw["password_reset_complete"]),
        name="password_reset_complete",
    ),
    path("invitations/", views.site_invitations, name="site_invitations"),
    path(
        "invitations/<int:pk>/revoke/",
        views.revoke_site_invitation,
        name="revoke_site_invitation",
    ),
]
