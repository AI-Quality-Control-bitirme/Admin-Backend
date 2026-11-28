"""Authentication and role-guard dependencies.

`get_current_user` is the integration seam for SCRUM-63 (authentication and RBAC).
Until SCRUM-63 wires real token/session verification here, requests without an
authenticated user receive 401 Unauthorized. Tests override `get_current_user`
to exercise role and company-isolation rules.
"""

from collections.abc import Callable

from fastapi import Depends, HTTPException, status

from app.models.enums import UserRole
from app.models.user import User


def get_current_user() -> User:
    """Return the signed-in User. Replaced by SCRUM-63 token authentication."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_active_user(
    current_user: User = Depends(get_current_user),
) -> User:
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )
    return current_user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    def dependency(
        current_user: User = Depends(get_current_active_user),
    ) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return current_user

    return dependency


def require_company_admin(
    current_user: User = Depends(require_roles(UserRole.COMPANY_ADMIN)),
) -> User:
    if current_user.company_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Company Admin account is not linked to a company",
        )
    return current_user


require_super_admin = require_roles(UserRole.SUPER_ADMIN)
