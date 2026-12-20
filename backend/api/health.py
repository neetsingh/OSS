"""HTTP endpoints for the main application."""

import logging

from fastapi import APIRouter, HTTPException
from sqlalchemy import literal, select

from backend.api.models import HealthResponse
from backend.core.session import api_session as connect
from backend.core.initialization import get_oss_systems

logger = logging.getLogger("backend.main")
router = APIRouter()
root_router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """
    Health check endpoint for load balancer and monitoring.
    
    Returns:
        Health status of all subsystems
    """
    systems = get_oss_systems()
    health = systems.health_check()
    
    # Check database connectivity
    db_status = "unreachable"
    try:
        with connect() as conn:
            conn.execute(select(literal(1)))
        db_status = "reachable"
    except Exception as e:
        logger.warning(f"Database health check failed: {e}")
    
    return HealthResponse(
        status="healthy" if db_status == "reachable" else "degraded",
        database=db_status,
        messaging="connected" if health.get("messaging") else "disconnected",
        assurance="initialized" if health.get("assurance") else "not_initialized",
        inventory="initialized" if health.get("inventory") else "not_initialized"
    )


@router.get("/health/ready")
def readiness_check():
    """
    Readiness check - indicates if service is ready to handle requests.
    
    Returns:
        {"ready": true} if all systems are initialized
    """
    systems = get_oss_systems()
    health = systems.health_check()
    
    # Check all subsystems are initialized
    all_ready = all([
        health.get("database"),
        health.get("messaging"),
        health.get("initialized")
    ])
    
    if not all_ready:
        raise HTTPException(status_code=503, detail="Service not ready")
    
    return {"ready": True}


@router.get("/health/live")
def liveness_check():
    """
    Liveness check - indicates if service process is alive.
    
    Returns:
        {"alive": true} if service is running
    """
    return {"alive": True}


@root_router.get("/")
def root():
    """Root endpoint with API information."""
    return {
        "name": "OSS Backend",
        "version": "0.1.0",
        "status": "running",
        "endpoints": {
            "health": "/health",
            "readiness": "/health/ready",
            "liveness": "/health/live",
            "orders": "/service-orders",
            "assurance": "/assurance",
            "docs": "/docs"
        }
    }

