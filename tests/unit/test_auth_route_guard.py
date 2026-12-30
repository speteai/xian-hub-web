from __future__ import annotations

from contracting_hub.models import Profile, User, UserRole, UserStatus
from contracting_hub.services.auth import RouteGuardMode, evaluate_route_guard
from contracting_hub.utils.meta import HOME_ROUTE


def _build_user(*, role: UserRole = UserRole.USER) -> User:
    user = User(
        id=42 if role is UserRole.USER else 7,
        email="alice@example.com" if role is UserRole.USER else "admin@example.com",
        password_hash="hashed",
        role=role,
        status=UserStatus.ACTIVE,
    )
    user.profile = Profile(
        username="alice" if role is UserRole.USER else "admin",
        display_name="Alice Validator" if role is UserRole.USER else "Local Admin",
    )
    return user


def test_evaluate_route_guard_handles_public_anonymous_authenticated_and_admin_access() -> None:
    user = _build_user(role=UserRole.USER)
    admin = _build_user(role=UserRole.ADMIN)

    assert (
        evaluate_route_guard(
            mode=RouteGuardMode.PUBLIC,
            user=None,
            login_route="/login",
            home_route=HOME_ROUTE,
        ).allow
        is True
    )

    anonymous_only = evaluate_route_guard(
        mode=RouteGuardMode.ANONYMOUS_ONLY,
        user=user,
        login_route="/login",
        home_route=HOME_ROUTE,
    )
    assert anonymous_only.allow is False
    assert anonymous_only.redirect_to == HOME_ROUTE

    authenticated = evaluate_route_guard(
        mode=RouteGuardMode.AUTHENTICATED,
        user=None,
        login_route="/login",
        home_route=HOME_ROUTE,
    )
    assert authenticated.allow is False
    assert authenticated.redirect_to == "/login"
    assert authenticated.remember_requested_path is True

    assert (
        evaluate_route_guard(
            mode=RouteGuardMode.AUTHENTICATED,
            user=admin,
            login_route="/login",
            home_route=HOME_ROUTE,
        ).allow
        is True
    )

    admin_only = evaluate_route_guard(
        mode=RouteGuardMode.ADMIN,
        user=user,
        login_route="/login",
        home_route=HOME_ROUTE,
        unauthorized_route="/forbidden",
    )
    assert admin_only.allow is False
    assert admin_only.redirect_to == "/forbidden"
    assert admin_only.remember_requested_path is False
