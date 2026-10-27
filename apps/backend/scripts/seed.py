import argparse

from sqlalchemy import select, update

from app.core.config import Settings
from app.core.security import PASSWORD_HASHER, new_id, utcnow
from app.db.session import create_database
from app.sessions.models import Household, User, UserSession


def seed(settings, *, reset_password=False):
    if settings.env == "production":
        raise ValueError("Local test-account seeding is disabled in production")
    password = settings.seed_password.get_secret_value() if settings.seed_password else ""
    if len(password) < 12 or password == "CHANGE_ME":
        raise ValueError("Set a local AF_SEED_PASSWORD with at least 12 characters")
    account = settings.seed_account.strip().casefold()
    if not account or len(account) > 128:
        raise ValueError("AF_SEED_ACCOUNT is invalid")
    encoded = PASSWORD_HASHER.hash(password)
    engine, sessions = create_database(settings)
    try:
        with sessions.begin() as db:
            user = db.scalar(select(User).where(User.account == account))
            if user:
                if reset_password:
                    user.password_hash = encoded
                    db.execute(
                        update(UserSession)
                        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
                        .values(revoked_at=utcnow())
                    )
                return "password_reset" if reset_password else "already_exists"
            household = Household(id=new_id("home"), name="本地测试家庭")
            db.add(household)
            db.flush()
            db.add(
                User(
                    id=new_id("user"),
                    household_id=household.id,
                    account=account,
                    password_hash=encoded,
                )
            )
        return "created"
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="Seed one controlled local test account")
    parser.add_argument("--reset-password", action="store_true")
    args = parser.parse_args()
    print(f"Local test account: {seed(Settings(), reset_password=args.reset_password)}")


if __name__ == "__main__":
    main()
