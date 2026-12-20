"""
Inventory Management and Reconciliation

Manages network inventory (satellites, beams, cells, gateways, services).
Tracks observed vs. intended state and provides reconciliation capabilities.
"""

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set

from backend.inventory.models import (
    InventoryRecord as InventoryRecord,
    ReconciliationFinding as ReconciliationFinding,
    ResourceLink as ResourceLink,
    ResourceState as ResourceState,
    ResourceType as ResourceType,
)

logger = logging.getLogger(__name__)


class InventoryDatabase:
    """In-memory inventory database with reconciliation capabilities."""

    def __init__(self):
        """Initialize inventory database."""
        self.records: Dict[str, InventoryRecord] = {}
        self.links: Dict[str, List[ResourceLink]] = {}
        self.reconciliation_history: List[ReconciliationFinding] = []
        self.coverage_map: Dict[str, Set[str]] = {}  # Regional coverage

    def add_record(self, record: InventoryRecord) -> None:
        """
        Add or update an inventory record.
        
        Args:
            record: Inventory record to add
        """
        existing = self.records.get(record.resource_id)
        
        if existing:
            # Update metadata
            record.first_observed = existing.first_observed
            record.last_updated = datetime.utcnow()
            logger.debug(f"Updated record: {record.resource_id}")
        else:
            logger.info(f"Added new record: {record.resource_id}")

        self.records[record.resource_id] = record

    def add_link(self, link: ResourceLink) -> None:
        """
        Add a resource link relationship.
        
        Args:
            link: Resource link to add
        """
        if link.source_resource_id not in self.links:
            self.links[link.source_resource_id] = []
        
        self.links[link.source_resource_id].append(link)
        logger.debug(f"Added link: {link.source_resource_id} -> {link.target_resource_id}")

    def get_record(self, resource_id: str) -> Optional[InventoryRecord]:
        """Get a record by resource ID."""
        return self.records.get(resource_id)

    def get_records_by_type(self, resource_type: ResourceType) -> List[InventoryRecord]:
        """Get all records of a specific type."""
        return [r for r in self.records.values() if r.resource_type == resource_type]

    def get_related_resources(
        self,
        resource_id: str,
        link_type: Optional[str] = None,
        depth: int = 1
    ) -> Dict[str, Any]:
        """
        Get resources related to a given resource.
        
        Args:
            resource_id: Starting resource ID
            link_type: Filter by link type (optional)
            depth: How many levels deep to traverse
        
        Returns:
            Graph of related resources
        """
        related = {
            "source": resource_id,
            "direct_links": [],
            "nested": {}
        }

        if resource_id not in self.links:
            return related

        for link in self.links[resource_id]:
            if link_type and link.link_type != link_type:
                continue

            target_record = self.get_record(link.target_resource_id)
            related["direct_links"].append({
                "target_id": link.target_resource_id,
                "target_name": target_record.name if target_record else "unknown",
                "link_type": link.link_type,
                "external_id": link.external_id
            })

            # Traverse deeper if depth allows
            if depth > 1:
                related["nested"][link.target_resource_id] = self.get_related_resources(
                    link.target_resource_id,
                    link_type,
                    depth - 1
                )

        return related

    def get_service_path_to_customer(
        self,
        service_instance_id: str,
        customer_id: str
    ) -> Optional[List[str]]:
        """
        Get the resource path from service to customer.
        
        Args:
            service_instance_id: Service instance ID
            customer_id: Customer/partner ID
        
        Returns:
            List of resource IDs in path, or None if no path found
        """
        # This would be implemented as a graph traversal
        # through the inventory relationships
        return None

    def add_coverage_data(
        self,
        region: str,
        satellite_id: str,
        beam_id: str,
        coverage_percentage: float
    ) -> None:
        """
        Add or update coverage information for a region.
        
        Args:
            region: Geographic region identifier
            satellite_id: Satellite providing coverage
            beam_id: Specific beam
            coverage_percentage: Coverage percentage (0-100)
        """
        region_key = f"{region}:{satellite_id}"
        if region_key not in self.coverage_map:
            self.coverage_map[region_key] = set()
        
        self.coverage_map[region_key].add(beam_id)

    def get_coverage_summary(self, region: str) -> Dict[str, Any]:
        """
        Get coverage summary for a region.
        
        Returns:
            Coverage information and gaps
        """
        coverage_items = {
            k: v for k, v in self.coverage_map.items()
            if k.startswith(f"{region}:")
        }

        return {
            "region": region,
            "total_satellites": len(set(k.split(":")[1] for k in coverage_items.keys())),
            "total_beams": len(set(b for beams in coverage_items.values() for b in beams)),
            "coverage_items": coverage_items
        }


class ReconciliationEngine:
    """Compares observed vs intended state and generates findings."""

    def __init__(self, inventory_db: InventoryDatabase):
        """
        Initialize reconciliation engine.
        
        Args:
            inventory_db: Inventory database to reconcile
        """
        self.inventory = inventory_db

    def reconcile_state(
        self,
        observed_state: Dict[str, Any],
        intended_state: Dict[str, Any],
        source: str = "manual"
    ) -> List[ReconciliationFinding]:
        """
        Compare observed state against intended state.
        
        Args:
            observed_state: Current state from network/external source
            intended_state: State we requested/configured
            source: Source of the reconciliation
        
        Returns:
            List of findings (mismatches, missing, unexpected)
        """
        findings: List[ReconciliationFinding] = []

        # Find missing resources (expected but not observed)
        for resource_id, intended in intended_state.items():
            if resource_id not in observed_state:
                findings.append(ReconciliationFinding(
                    finding_type="missing",
                    resource_id=resource_id,
                    resource_type=ResourceType[intended.get("type", "DEVICE")],
                    expected_state=intended,
                    severity="error",
                    recommendation=f"Check if {resource_id} failed to activate",
                    requires_manual_review=True
                ))

        # Find unexpected resources (observed but not expected)
        for resource_id, observed in observed_state.items():
            if resource_id not in intended_state:
                findings.append(ReconciliationFinding(
                    finding_type="unexpected",
                    resource_id=resource_id,
                    resource_type=ResourceType[observed.get("type", "DEVICE")],
                    observed_state=observed,
                    severity="warning",
                    recommendation=f"Investigate unexpected {resource_id}",
                    requires_manual_review=True
                ))

        # Find state mismatches (different state for same resource)
        for resource_id, intended in intended_state.items():
            if resource_id in observed_state:
                observed = observed_state[resource_id]
                if intended.get("state") != observed.get("state"):
                    findings.append(ReconciliationFinding(
                        finding_type="mismatch",
                        resource_id=resource_id,
                        resource_type=ResourceType[intended.get("type", "DEVICE")],
                        expected_state=intended.get("state"),
                        observed_state=observed.get("state"),
                        severity="warning" if observed.get("state") == "degraded" else "error",
                        recommendation=f"Verify state of {resource_id}",
                        requires_manual_review=True
                    ))

        # Record findings
        self.inventory.reconciliation_history.extend(findings)
        return findings

    def check_data_freshness(
        self,
        max_age_seconds: int = 3600
    ) -> List[ReconciliationFinding]:
        """
        Check if inventory data is stale.
        
        Args:
            max_age_seconds: Maximum acceptable age for data
        
        Returns:
            List of findings for stale data
        """
        findings: List[ReconciliationFinding] = []
        now = datetime.utcnow()

        for record in self.inventory.records.values():
            age = (now - record.last_observed).total_seconds()
            if age > max_age_seconds:
                findings.append(ReconciliationFinding(
                    finding_type="stale",
                    resource_id=record.resource_id,
                    resource_type=record.resource_type,
                    severity="warning",
                    recommendation=f"Refresh data for {record.resource_id}",
                    requires_manual_review=True
                ))

        return findings

    def validate_completeness(self) -> Dict[str, Any]:
        """
        Validate that inventory data is complete and consistent.
        
        Returns:
            Completeness report
        """
        report = {
            "timestamp": datetime.utcnow().isoformat(),
            "total_records": len(self.inventory.records),
            "records_by_type": {},
            "orphaned_records": [],
            "broken_links": [],
            "data_quality_issues": []
        }

        # Count by type
        for resource_type in ResourceType:
            count = len(self.inventory.get_records_by_type(resource_type))
            if count > 0:
                report["records_by_type"][resource_type.value] = count

        # Find orphaned records (no links to other resources)
        for record in self.inventory.records.values():
            if not record.links and not any(
                link.target_resource_id == record.resource_id
                for links in self.inventory.links.values()
                for link in links
            ):
                if record.resource_type not in [ResourceType.SATELLITE]:
                    report["orphaned_records"].append(record.resource_id)

        # Find broken links
        for source_id, links in self.inventory.links.items():
            for link in links:
                if link.target_resource_id not in self.inventory.records:
                    report["broken_links"].append({
                        "source": source_id,
                        "target": link.target_resource_id,
                        "type": link.link_type
                    })

        return report

    def generate_reconciliation_report(self) -> Dict[str, Any]:
        """
        Generate comprehensive reconciliation report.
        
        Returns:
            Detailed reconciliation report
        """
        recent_findings = [
            f for f in self.inventory.reconciliation_history
            if f.detected_at > datetime.utcnow() - timedelta(hours=24)
        ]

        report = {
            "generated_at": datetime.utcnow().isoformat(),
            "findings_summary": {
                "total": len(recent_findings),
                "by_type": {},
                "by_severity": {},
                "requiring_action": 0
            },
            "findings": []
        }

        for finding in recent_findings:
            report["findings"].append({
                "type": finding.finding_type,
                "resource_id": finding.resource_id,
                "severity": finding.severity,
                "recommendation": finding.recommendation,
                "requires_manual_review": finding.requires_manual_review,
                "detected_at": finding.detected_at.isoformat()
            })

            # Count by type and severity
            report["findings_summary"]["by_type"][finding.finding_type] = \
                report["findings_summary"]["by_type"].get(finding.finding_type, 0) + 1
            
            report["findings_summary"]["by_severity"][finding.severity] = \
                report["findings_summary"]["by_severity"].get(finding.severity, 0) + 1
            
            if finding.requires_manual_review:
                report["findings_summary"]["requiring_action"] += 1

        return report


class InventorySnapshot:
    """Captures point-in-time snapshot of inventory state."""

    def __init__(self, inventory_db: InventoryDatabase):
        """
        Create a snapshot.
        
        Args:
            inventory_db: Database to snapshot
        """
        self.snapshot_time = datetime.utcnow()
        self.records = dict(inventory_db.records)
        self.links = dict(inventory_db.links)
        self.coverage = dict(inventory_db.coverage_map)

    def compare_with_current(self, current_db: InventoryDatabase) -> Dict[str, Any]:
        """
        Compare snapshot with current state.
        
        Args:
            current_db: Current inventory database
        
        Returns:
            Comparison results
        """
        changes = {
            "snapshot_time": self.snapshot_time.isoformat(),
            "current_time": datetime.utcnow().isoformat(),
            "added_records": [],
            "removed_records": [],
            "modified_records": [],
            "added_links": [],
            "removed_links": []
        }

        # Find added and removed records
        current_ids = set(current_db.records.keys())
        snapshot_ids = set(self.records.keys())

        for rid in current_ids - snapshot_ids:
            changes["added_records"].append(rid)

        for rid in snapshot_ids - current_ids:
            changes["removed_records"].append(rid)

        # Find modified records
        for rid in current_ids & snapshot_ids:
            if current_db.records[rid].last_updated > self.records[rid].last_updated:
                changes["modified_records"].append({
                    "resource_id": rid,
                    "old_state": self.records[rid].state.value,
                    "new_state": current_db.records[rid].state.value
                })

        return changes

    def export_as_json(self) -> str:
        """Export snapshot as JSON."""
        data = {
            "snapshot_time": self.snapshot_time.isoformat(),
            "records": {
                rid: record.to_dict()
                for rid, record in self.records.items()
            },
            "links": {
                source: [
                    {
                        "target": link.target_resource_id,
                        "type": link.link_type,
                        "external_id": link.external_id
                    }
                    for link in links
                ]
                for source, links in self.links.items()
            }
        }
        return json.dumps(data, indent=2)


def initialize_inventory_subsystem() -> Dict[str, Any]:
    """
    Initialize the inventory management subsystem.
    
    Returns:
        Dictionary containing inventory components
    """
    inventory_db = InventoryDatabase()
    reconciliation_engine = ReconciliationEngine(inventory_db)

    logger.info("Inventory subsystem initialized")

    return {
        "inventory_db": inventory_db,
        "reconciliation_engine": reconciliation_engine
    }
