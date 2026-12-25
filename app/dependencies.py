from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import get_db
from app.models import Role, User
from app.security import get_current_user, require_role
from app.services.provider import ProviderClient, get_provider

Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]
Provider = Annotated[ProviderClient, Depends(get_provider)]

AnyUser = Annotated[User, Depends(get_current_user)]
Admin = Annotated[User, Depends(require_role(Role.ADMIN))]
Operator = Annotated[User, Depends(require_role(Role.ADMIN, Role.OPERATOR))]
Auditor = Annotated[User, Depends(require_role(Role.ADMIN, Role.AUDITOR))]
