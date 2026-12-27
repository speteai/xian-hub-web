"""Accounts for tests that need more than a registration."""

from sqlmodel import Session

from contracting_hub.models import User, utc_now
from contracting_hub.services.auth import register_user


def register_confirmed_user(*, session: Session, **registration: object) -> User:
    """Register an account whose owner opened the link that was mailed to it."""
    user = register_user(session=session, **registration)
    user.email_confirmed_at = utc_now()
    session.commit()
    return user
