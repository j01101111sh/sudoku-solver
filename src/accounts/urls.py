"""URL routing for optional user accounts, saved puzzle library, and statistics."""

from django.urls import path

from accounts.views import (
    AccountLoginView,
    AccountLogoutView,
    dashboard_view,
    delete_saved_puzzle_view,
    password_reset_done_view,
    password_reset_view,
    register_view,
    toggle_saved_puzzle_view,
)

app_name = "accounts"

urlpatterns = [
    path("", dashboard_view, name="dashboard"),
    path("register/", register_view, name="register"),
    path("login/", AccountLoginView.as_view(), name="login"),
    path("logout/", AccountLogoutView.as_view(), name="logout"),
    path("password-reset/", password_reset_view, name="password_reset"),
    path("password-reset/done/", password_reset_done_view, name="password_reset_done"),
    path("saved/<slug:slug>/toggle/", toggle_saved_puzzle_view, name="toggle_saved_puzzle"),
    path("saved/<int:saved_id>/delete/", delete_saved_puzzle_view, name="delete_saved_puzzle"),
]
