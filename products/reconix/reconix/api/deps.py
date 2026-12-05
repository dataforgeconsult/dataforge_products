from __future__ import annotations

import secrets
from typing import Optional

from fastapi import Header, HTTPException, Query, status

from ..settings import get_settings


def require_api_key(x_api_key: Optional[str] = Header(default=None), x_user: Optional[str] = Header(default=None),
                    api_key: Optional[str] = Query(default=None, include_in_schema=False)) -> str:
    """API-key auth (header X-API-Key, or ?api_key= for browser EventSource). Returns caller identity (X-User or 'api')."""
    x_api_key = x_api_key or api_key
    keys = get_settings().api_key_list
    if keys and not any(x_api_key and secrets.compare_digest(x_api_key, k) for k in keys):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or missing X-API-Key")
    return x_user or "api"
