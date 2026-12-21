import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, StringConstraints

from app.models.enums import UserRole


def _check_password(value: str) -> str:
    # bcrypt only uses the first 72 bytes of a password.
    if len(value.encode("utf-8")) > 72:
        raise ValueError("Password must be at most 72 bytes")
    return value


FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Password = Annotated[str, StringConstraints(min_length=8), AfterValidator(_check_password)]
Email = Annotated[EmailStr, AfterValidator(str.lower)]


class UserUpdate(BaseModel):
    full_name: FullName
    email: Email
    role: UserRole
    team_id: uuid.UUID | None
    is_active: bool


class UserCreate(BaseModel):
    team_id: uuid.UUID | None = None
    is_active: bool = True
    full_name: FullName
    email: Email
    password: Password
    role: UserRole


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    company_id: uuid.UUID | None
    email: str
    full_name: str
    role: UserRole
    is_active: bool
    created_at: datetime
    team_id: uuid.UUID | None = None


class TeamCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class TeamRead(TeamCreate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


class RepresentativeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    full_name: str
