from datetime import timedelta

from sqlalchemy import case, select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.security import token_digest
from app.sessions.models import Household, LoginBucket, User, UserSession


def find_user(db, account: str):
    return db.execute(
        select(User, Household).join(Household).where(User.account == account)
    ).one_or_none()


def find_session(db, token: str):
    return db.execute(
        select(UserSession, User, Household)
        .join(User, UserSession.user_id == User.id)
        .join(Household, User.household_id == Household.id)
        .where(UserSession.token_digest == token_digest(token))
    ).one_or_none()


def revoke_session(db, token: str | None, now):
    if token:
        db.execute(
            update(UserSession)
            .where(
                UserSession.token_digest == token_digest(token), UserSession.revoked_at.is_(None)
            )
            .values(revoked_at=now)
        )


def increment_bucket(db, scope: str, value: str, now, window_seconds: int):
    key = token_digest(f"{scope}:{value}")
    expires = now + timedelta(seconds=window_seconds)
    statement = insert(LoginBucket).values(key_digest=key, attempts=1, expires_at=expires)
    statement = statement.on_conflict_do_update(
        index_elements=[LoginBucket.key_digest],
        set_={
            "attempts": case((LoginBucket.expires_at <= now, 1), else_=LoginBucket.attempts + 1),
            "expires_at": case(
                (LoginBucket.expires_at <= now, expires), else_=LoginBucket.expires_at
            ),
        },
    ).returning(LoginBucket.attempts)
    return db.scalar(statement)
