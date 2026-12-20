"""Metrics produced by the service-order API."""

from prometheus_client import CollectorRegistry, Counter

registry = CollectorRegistry()
orders_received = Counter(
    "orders_received_total", "Accepted order submissions", ["partner_id", "duplicate"], registry=registry,
)

_MAX_TRACKED_PARTNERS = 50
_TRACKED_PARTNERS: set[str] = set()


def bounded_partner_label(partner_id: str) -> str:
    """Bound Prometheus label cardinality by capping distinct partner IDs."""
    if partner_id in _TRACKED_PARTNERS:
        return partner_id
    if len(_TRACKED_PARTNERS) < _MAX_TRACKED_PARTNERS:
        _TRACKED_PARTNERS.add(partner_id)
        return partner_id
    return "other"
