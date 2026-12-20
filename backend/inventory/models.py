"""Data models for the inventory subsystem."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional


class ResourceType(Enum):
    """Types of resources in the network."""
    SATELLITE = "satellite"
    BEAM = "beam"
    CELL = "cell"
    GATEWAY = "gateway"
    CORE_SERVICE = "core_service"
    PARTNER_INTERCONNECT = "partner_interconnect"
    DEVICE = "device"
    SERVICE_INSTANCE = "service_instance"


class ResourceState(Enum):
    """State of a resource."""
    PLANNED = "planned"
    CONFIGURED = "configured"
    CONNECTED = "connected"
    ACTIVE = "active"
    DEGRADED = "degraded"
    OFFLINE = "offline"
    RETIRED = "retired"


@dataclass
class ResourceLink:
    """Represents a relationship between resources."""
    source_resource_id: str
    target_resource_id: str
    link_type: str  # e.g., "has_beam", "serves", "connected_via"
    external_id: Optional[str] = None
    source: str = "unknown"  # Where this link came from
    observed_time: datetime = field(default_factory=datetime.utcnow)
    validity_start: datetime = field(default_factory=datetime.utcnow)
    validity_end: Optional[datetime] = None
    is_valid: bool = True
    freshness_seconds: int = 3600  # How fresh the data should be


@dataclass
class InventoryRecord:
    """Represents a network resource in inventory."""
    resource_id: str
    resource_type: ResourceType
    name: str
    external_id: Optional[str] = None
    state: ResourceState = ResourceState.PLANNED
    
    # Tracking metadata
    source: str = "unknown"  # Where this record came from
    first_observed: datetime = field(default_factory=datetime.utcnow)
    last_observed: datetime = field(default_factory=datetime.utcnow)
    last_updated: datetime = field(default_factory=datetime.utcnow)
    
    # Validity tracking
    validity_start: datetime = field(default_factory=datetime.utcnow)
    validity_end: Optional[datetime] = None
    is_valid: bool = True
    
    # Additional attributes
    attributes: Dict[str, Any] = field(default_factory=dict)
    
    # Links to other resources
    links: List[ResourceLink] = field(default_factory=list)
    
    # 3GPP and standard mappings
    standard_mappings: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "resource_id": self.resource_id,
            "resource_type": self.resource_type.value,
            "name": self.name,
            "external_id": self.external_id,
            "state": self.state.value,
            "source": self.source,
            "first_observed": self.first_observed.isoformat(),
            "last_observed": self.last_observed.isoformat(),
            "last_updated": self.last_updated.isoformat(),
            "validity_start": self.validity_start.isoformat(),
            "validity_end": self.validity_end.isoformat() if self.validity_end else None,
            "is_valid": self.is_valid,
            "attributes": self.attributes,
            "standard_mappings": self.standard_mappings
        }


@dataclass
class ReconciliationFinding:
    """Result of comparing observed vs intended state."""
    finding_type: str  # "missing", "unexpected", "mismatch", "stale"
    resource_id: str
    resource_type: ResourceType
    expected_state: Optional[Any] = None
    observed_state: Optional[Any] = None
    severity: str = "info"  # info, warning, error, critical
    recommendation: str = ""
    detected_at: datetime = field(default_factory=datetime.utcnow)
    is_actionable: bool = False
    requires_manual_review: bool = True

