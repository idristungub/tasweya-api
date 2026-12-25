from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError

from app.dependencies import Admin, AnyUser, AppSettings, Db
from app.errors import Conflict
from app.models import User
from app.schemas import Token, UserCreate, UserOut
from app.security import authenticate, create_access_token, password_hasher
from app.services import audit

router = APIRouter(tags=["Users"])


@router.post("/auth/token")
def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()], db: Db, settings: AppSettings
) -> Token:
    user = authenticate(db, form.username, form.password)
    if user is None:
        audit.record(db, "anonymous", "login.failed", "user", form.username[:64])
        db.commit()
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return Token(access_token=create_access_token(user, settings))


@router.get("/users/me", response_model=UserOut)
def read_me(user: AnyUser):
    return user


@router.post("/users", status_code=status.HTTP_201_CREATED, response_model=UserOut)
def create_user(data: UserCreate, db: Db, admin: Admin):
    user = User(
        username=data.username,
        password_hash=password_hasher.hash(data.password),
        role=data.role,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise Conflict("Username is already taken") from exc
    audit.record(db, admin.username, "user.created", "user", user.id, role=user.role.value)
    db.commit()
    return user
