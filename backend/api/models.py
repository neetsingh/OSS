"""Request and response models for the main API."""

from typing import Annotated, Optional
from pydantic import BaseModel, Field


Text = Annotated[str, Field(min_length=1, max_length=200, pattern=r".*\S.*")]


class HealthResponse(BaseModel):
    """Health check response model."""
    status: str
    database: str
    messaging: Optional[str] = None
    assurance: Optional[str] = None
    inventory: Optional[str] = None

