"""
OSS Backend - Main Application Entry Point

Integrated FastAPI application with:
- Order management API
- Assurance and observability subsystems
- Kafka messaging
- PostgreSQL database
- OpenTelemetry instrumentation
"""

import logging
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from backend.core.initialization import configure_logging, initialize_oss, shutdown_oss
from backend.core.tracing import configure_tracing
from backend.assurance.telemetry import router as demo_telemetry_router
from backend.assurance.telemetry import shutdown_demo_telemetry
from backend.api.health import root_router, router as health_router
from backend.api.inventory import router as inventory_router
from backend.api.orders import router as orders_router
from backend.api.tmf_orders_inventory import router as tmf_router
from backend.api.tmf_orders_inventory import inventory_router as tmf_inventory_router
from backend.api.bulk_orders import router as bulk_orders_router
from backend.api.reconciliation import router as reconciliation_router
from backend.api.tracing import router as tracing_router
from backend.api.local_login import router as local_login_router
from backend.core.auth import get_auth_context, require_admin, signing_key

logger = logging.getLogger(__name__)

# Configure logging
configure_logging("INFO")


# Lifespan context manager for startup/shutdown
@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    
    Handles startup and shutdown of OSS subsystems.
    """
    # Startup
    logger.info("Starting OSS Backend...")
    signing_key()
    
    if not initialize_oss():
        logger.error("Failed to initialize OSS subsystems")
        raise RuntimeError("Failed to initialize OSS subsystems")
    
    logger.info("OSS subsystems initialized successfully")
    
    yield
    
    # Shutdown
    logger.info("Shutting down OSS Backend...")
    shutdown_oss()
    shutdown_demo_telemetry()
    tracing_provider.shutdown()
    logger.info("OSS subsystems shutdown complete")


# Create FastAPI app
app = FastAPI(
    title="OSS Backend",
    description="Operations Support System for Satellite Network Management",
    version="0.1.0",
    lifespan=lifespan
)
tracing_provider = configure_tracing("oss-api")
FastAPIInstrumentor.instrument_app(app, tracer_provider=tracing_provider, excluded_urls="metrics")

@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/tmf-api/"):
        return JSONResponse(status_code=400, content={
            "code": "INVALID_REQUEST", "errors": jsonable_encoder(exc.errors()),
        })
    return await request_validation_exception_handler(request, exc)


_cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=bool(_cors_origins),
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)


# Health check endpoints
app.include_router(health_router)

app.include_router(orders_router, dependencies=[Depends(get_auth_context)])
app.include_router(local_login_router)

app.include_router(inventory_router, dependencies=[Depends(get_auth_context)])
app.include_router(tmf_router)
app.include_router(bulk_orders_router)
app.include_router(tmf_inventory_router)
app.include_router(reconciliation_router, dependencies=[Depends(get_auth_context)])
app.include_router(tracing_router, dependencies=[Depends(get_auth_context)])
app.include_router(demo_telemetry_router)


# Root endpoint
app.include_router(root_router)


if __name__ == "__main__":
    import uvicorn
    
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=False,
        log_level="info"
    )
