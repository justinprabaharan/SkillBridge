from typing import Annotated

from fastapi import Header, HTTPException

from .config import get_settings


def get_current_owner_id(
    development_user: Annotated[
        str,
        Header(alias="X-Development-User", min_length=1, max_length=128),
    ] = "development-user",
) -> str:
    """Development-only identity seam; replace with authenticated identity in production."""
    if get_settings().environment.strip().lower() != "development":
        raise HTTPException(
            status_code=503,
            detail="Authenticated identity is not configured.",
        )
    owner_id = development_user.strip()
    if not owner_id:
        raise HTTPException(status_code=400, detail="Development identity cannot be blank.")
    return owner_id
