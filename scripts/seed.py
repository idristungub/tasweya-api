"""Create the three demo users. Passwords come from .env. Safe to run more than once."""

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import select

from app.database import SessionLocal
from app.models import Role, User
from app.security import password_hasher
from app.services import audit


class SeedSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    seed_admin_password: str
    seed_operator_password: str
    seed_auditor_password: str


def main() -> None:
    settings = SeedSettings()
    passwords = {
        Role.ADMIN: settings.seed_admin_password,
        Role.OPERATOR: settings.seed_operator_password,
        Role.AUDITOR: settings.seed_auditor_password,
    }
    with SessionLocal() as db:
        for role, password in passwords.items():
            if db.scalar(select(User).where(User.username == role.value)):
                print(f"{role.value}: already exists")
                continue
            user = User(
                username=role.value, password_hash=password_hasher.hash(password), role=role
            )
            db.add(user)
            db.flush()
            audit.record(db, "system", "user.created", "user", user.id, role=role.value)
            print(f"{role.value}: created")
        db.commit()


if __name__ == "__main__":
    main()
