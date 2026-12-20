"""Shared, side-effect-free live inventory drift classifier."""

from collections import Counter, defaultdict

TYPES = ("MISSING_IN_STUB", "MISSING_IN_INVENTORY", "STATE_MISMATCH")
CORE_FIELDS = ("partnerId", "imsi", "orderId", "externalId", "activationRef", "serviceSpec")
NTN_POLICY_FIELDS = ("subscriberState", "msisdn", "apnName", "dataMode", "qosTier", "allowedRegions", "roamingRoutes")
EVIDENCE_FIELDS = (
    "id", "deviceId", "state", "partnerId", "imsi", "orderId", "externalId", "activationRef", "serviceSpec",
    *NTN_POLICY_FIELDS,
)


def _normalize(value):
    if isinstance(value, list):
        return sorted(value)
    return value


def _mismatched_fields(service, activation) -> list[str]:
    """Return all core and present NTN policy fields that differ between records."""
    diffs = [field for field in CORE_FIELDS if service.get(field) != activation.get(field)]
    for field in NTN_POLICY_FIELDS:
        if field in service or field in activation:
            if _normalize(service.get(field)) != _normalize(activation.get(field)):
                diffs.append(field)
    return diffs


def classify(inventory, activations):
    services = defaultdict(list)
    stubs = defaultdict(list)
    parked_stubs = defaultdict(list)
    for service in inventory:
        services[service["deviceId"]].append(service)
    for activation in activations:
        if activation["state"] == "ACTIVE":
            stubs[activation["deviceId"]].append(activation)
        elif activation["state"] == "PARKED":
            parked_stubs[activation["deviceId"]].append(activation)
    findings = []
    for device in sorted(services.keys() | stubs.keys() | parked_stubs.keys()):
        all_services = services[device]
        active = [service for service in all_services if service["state"] == "ACTIVE"]
        records = stubs[device]
        parked = parked_stubs[device]
        if len(active) > 1 or len(records) > 1 or (records and not active and len(all_services) > 1):
            def identity(row):
                return (row.get("partnerId"), row.get("imsi"))

            active_by_identity = {identity(row): row for row in active}
            records_by_identity = {identity(row): row for row in records}
            if (len(active) == len(active_by_identity) == len(records) == len(records_by_identity)
                    and all(partner and imsi for partner, imsi in active_by_identity)
                    and active_by_identity.keys() == records_by_identity.keys()
                    and all(
                        not _mismatched_fields(service, records_by_identity[key])
                        for key, service in active_by_identity.items()
                    )):
                continue
            findings.append({"driftType": "STATE_MISMATCH", "deviceId": device, "reason": "AMBIGUOUS_DEVICE"})
            continue
        service = active[0] if active else (all_services[0] if all_services else None)
        activation = records[0] if records else None
        if active and not activation and parked:
            # Order/inventory expects ACTIVE, but the stub/network subscriber is still PARKED.
            parked_record = parked[0]
            finding = {
                "driftType": "STATE_MISMATCH",
                "deviceId": device,
                "reason": "SUBSCRIBER_PARKED",
                "serviceId": service["id"] if service else None,
                "activationRef": parked_record.get("activationRef"),
                "mismatchedFields": ["subscriberState"],
            }
            findings.append(finding)
            continue
        if active and not activation:
            kind = "MISSING_IN_STUB"
            diffs = []
        elif activation and not active:
            kind = "MISSING_IN_INVENTORY"
            diffs = []
        elif activation and active:
            diffs = _mismatched_fields(service, activation)
            if not diffs:
                continue
            kind = "STATE_MISMATCH"
        else:
            continue
        finding = {
            "driftType": kind, "deviceId": device,
            "serviceId": service["id"] if service else None,
            "activationRef": activation["activationRef"] if activation else None,
        }
        if diffs:
            finding["mismatchedFields"] = diffs
        findings.append(finding)
    counts = Counter(item["driftType"] for item in findings)
    return {"counts": {kind: counts[kind] for kind in TYPES}, "findings": findings}


def evidence(inventory, activations, findings):
    """Capture only fields compared by the classifier, including ambiguous and parked records."""
    devices = defaultdict(lambda: {"inventory": [], "activation": []})
    for service in inventory:
        devices[service["deviceId"]]["inventory"].append({key: service.get(key) for key in EVIDENCE_FIELDS})
    for activation in activations:
        if activation["state"] in ("ACTIVE", "PARKED"):
            devices[activation["deviceId"]]["activation"].append(
                {key: activation.get(key) for key in EVIDENCE_FIELDS}
            )
    for records in devices.values():
        for source in ("inventory", "activation"):
            records[source].sort(key=lambda row: tuple(str(row.get(field) or "") for field in EVIDENCE_FIELDS))
    by_device = {finding["deviceId"]: finding for finding in findings}
    return [
        {"deviceId": device, "inventory": records["inventory"], "activation": records["activation"],
         "finding": by_device.get(device)}
        for device, records in sorted(devices.items())
    ]
