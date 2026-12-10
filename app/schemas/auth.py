from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

from app.schemas.user import Email, UserRead


class LoginRequest(BaseModel):
    email: Email
    password: Annotated[str, StringConstraints(min_length=1, max_length=72)]


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserRead
    company_name: str | None
