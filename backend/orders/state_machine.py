"""Allowed order transitions, independent of persistence and transport."""

TRANSITIONS = {
    "accepted": frozenset({"processing"}),
    "processing": frozenset({"pending_retry", "completed", "failed"}),
    "pending_retry": frozenset({"processing", "failed"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "manual_review": frozenset(),
}
PUBLIC_STATE = {
    "accepted": "ACKNOWLEDGED", "processing": "IN_PROGRESS", "pending_retry": "PENDING_RETRY",
    "completed": "COMPLETED", "failed": "FAILED", "manual_review": "HELD",
}


def transition(current: str, target: str) -> str:
    if target not in TRANSITIONS.get(current, frozenset()):
        raise ValueError(f"Invalid order transition: {current} -> {target}")
    return target
