"""Shared FastAPI route dependencies."""

from typing import Annotated

from fastapi import Header, HTTPException


def require_report_token(
    x_report_token: Annotated[str | None, Header(alias="X-Report-Token")] = None,
) -> str:
    """Validate and return the stripped X-Report-Token header or raise 401."""
    if not x_report_token or not x_report_token.strip():
        raise HTTPException(status_code=401, detail="X-Report-Token header is required.")
    return x_report_token.strip()
