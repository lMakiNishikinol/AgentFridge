import logging
import secrets
from dataclasses import dataclass
from datetime import timedelta

from app.core.errors import AppError
from app.core.security import (
    PASSWORD_HASHER,
    Principal,
    new_id,
    token_digest,
    utcnow,
    verify_password,
)
from app.db.transactions import run_transaction
from app.sessions import repository
from app.sessions.models import UserSession
from app.sessions.schemas import HouseholdSummary, SessionData

logger = logging.getLogger("agentfridge.auth")


@dataclass(frozen=True)
class LoginResult:
    token: str
    data: SessionData


def session_data(row) -> SessionData:
    session, user, household = row
    return SessionData(
        user_id=user.id,
        household=HouseholdSummary(household_id=household.id, name=household.name),
        csrf_token=session.csrf_token,
        expires_at=session.expires_at,
    )


class SessionService:
    def __init__(self, session_factory, settings):
        self.sessions = session_factory
        self.settings = settings
        self.dummy_hash = PASSWORD_HASHER.hash(secrets.token_urlsafe(32))

    def enforce_login_limit(self, account: str, peer: str) -> None:
        now = utcnow()
        ip_count = run_transaction(
            self.sessions,
            lambda db: repository.increment_bucket(
                db, "ip", peer, now, self.settings.login_window_seconds
            ),
        )
        if ip_count > self.settings.login_ip_limit:
            raise self.rate_limited()
        account_count = run_transaction(
            self.sessions,
            lambda db: repository.increment_bucket(
                db, "account", account, now, self.settings.login_window_seconds
            ),
        )
        if account_count > self.settings.login_account_limit:
            raise self.rate_limited()

    def rate_limited(self) -> AppError:
        return AppError(
            429,
            "RATE_LIMITED",
            "登录尝试过于频繁，请稍后重试",
            headers={"Retry-After": str(self.settings.login_window_seconds)},
        )

    def login(self, account: str, password: str, peer: str, previous_token=None) -> LoginResult:
        self.enforce_login_limit(account, peer)
        # Do not hold a database connection while computing an expensive password hash.
        with self.sessions() as db:
            row = repository.find_user(db, account)
            user_id = row.User.id if row else None
            encoded = row.User.password_hash if row else self.dummy_hash
            active = row.User.active if row else False
        if not verify_password(password, encoded) or not active:
            logger.info("login_rejected")
            raise AppError(401, "UNAUTHENTICATED", "账号或密码不正确")
        token = secrets.token_urlsafe(32)
        now = utcnow()
        with self.sessions.begin() as db:
            row = repository.find_user(db, account)
            if (
                not row
                or not row.User.active
                or row.User.id != user_id
                or row.User.password_hash != encoded
            ):
                raise AppError(401, "UNAUTHENTICATED", "账号或密码不正确")
            repository.revoke_session(db, previous_token, now)
            session = UserSession(
                id=new_id("sess"),
                user_id=user_id,
                token_digest=token_digest(token),
                csrf_token=secrets.token_urlsafe(32),
                expires_at=now + timedelta(seconds=self.settings.session_ttl_seconds),
            )
            db.add(session)
            db.flush()
            data = session_data((session, row.User, row.Household))
        logger.info("login_succeeded")
        return LoginResult(token=token, data=data)

    def authenticate(self, token: str | None) -> Principal:
        if not token or len(token) > 128:
            raise AppError(401, "UNAUTHENTICATED", "请先登录")
        with self.sessions() as db:
            row = repository.find_session(db, token)
            if (
                not row
                or not row.User.active
                or row.UserSession.revoked_at is not None
                or row.UserSession.expires_at <= utcnow()
            ):
                raise AppError(401, "UNAUTHENTICATED", "会话已失效，请重新登录")
            return Principal(
                user_id=row.User.id,
                household_id=row.Household.id,
                session_id=row.UserSession.id,
                csrf_token=row.UserSession.csrf_token,
                expires_at=row.UserSession.expires_at,
            )

    def current(self, token: str | None) -> SessionData:
        if not token or len(token) > 128:
            raise AppError(401, "UNAUTHENTICATED", "请先登录")
        with self.sessions() as db:
            row = repository.find_session(db, token)
            if (
                not row
                or not row.User.active
                or row.UserSession.revoked_at is not None
                or row.UserSession.expires_at <= utcnow()
            ):
                raise AppError(401, "UNAUTHENTICATED", "会话已失效，请重新登录")
            return session_data(row)

    def logout(self, token: str | None, csrf_token: str | None) -> None:
        if not token or len(token) > 128:
            return
        with self.sessions.begin() as db:
            row = repository.find_session(db, token)
            if row is None:
                return
            if (
                not csrf_token
                or not csrf_token.isascii()
                or not secrets.compare_digest(row.UserSession.csrf_token, csrf_token)
            ):
                raise AppError(403, "FORBIDDEN", "CSRF 校验失败")
            repository.revoke_session(db, token, utcnow())
        logger.info("logout_succeeded")
