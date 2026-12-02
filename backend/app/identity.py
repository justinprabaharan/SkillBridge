from typing import Annotated
from ipaddress import ip_address

from fastapi import Header, HTTPException, Request

from .config import get_settings


def get_current_owner_id(
    request: Request,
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
    try:
        loopback = request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        loopback = False
    if not loopback or any(
        header in request.headers
        for header in ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip")
    ):
        raise HTTPException(status_code=403, detail="Development identity requires a direct loopback connection.")
    owner_id = development_user.strip()
    if not owner_id:
        raise HTTPException(status_code=400, detail="Development identity cannot be blank.")
    return owner_id
