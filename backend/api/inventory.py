"""HTTP endpoints for the main application."""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.core.auth import AuthContext, get_auth_context, require_partner_scope
from backend.core.session import api_session as connect
from backend.inventory.queries import service_rows

logger = logging.getLogger("backend.main")
router = APIRouter()


@router.get("/services")
def list_services(
    partner_id: UUID | None = None,
    device: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    state: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    ctx: AuthContext = Depends(get_auth_context),
):
    """List inventory by partner, device, and/or configuration state."""
    if partner_id is not None:
        require_partner_scope(partner_id, ctx)
    try:
        with connect() as conn:
            services = service_rows(conn, partner_id, device, state, None if ctx.is_admin else ctx.partner_ids)
        
        return {"services": services, "count": len(services)}
    except Exception as exc:
        logger.error(f"Service list retrieval failed: {exc}")
        raise HTTPException(status_code=500, detail="Internal server error") from exc

