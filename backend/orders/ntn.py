"""NTN activation intent carried by the simulated provisioning workflow."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ActivationIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    imsi: str = Field(pattern=r"^[0-9]{5,15}$")
    msisdn: str = Field(pattern=r"^\+?[1-9][0-9]{6,14}$")
    imsiType: Literal["OSS_LOCAL", "MNO_ROAMING"]
    subscriberState: Literal["ACTIVE", "PARKED"]
    dataMode: Literal["IP", "NIDD"]
    apnName: str = Field(min_length=1, max_length=200)
    allowedRegions: list[str] = Field(min_length=1)
    qosTier: str = Field(min_length=1, max_length=200)
    roamingRoutes: list[Literal[
        "S6a", "N8", "N12", "N13",
        "S8", "N9",
        "SGd", "S6c", "N20", "N21",
        "T6a", "T6b", "N29", "N33",
    ]] | None = None
    priority: str | None = None

    @model_validator(mode="after")
    def validate_intent(self):
        if any(not region.strip() for region in self.allowedRegions):
            raise ValueError("Allowed regions must be non-empty")
        if self.imsiType == "MNO_ROAMING":
            if not self.roamingRoutes or len(set(self.roamingRoutes)) != len(self.roamingRoutes):
                raise ValueError("Select distinct roaming routes for MNO roaming")
        elif self.roamingRoutes is not None:
            raise ValueError("Roaming routes apply only to MNO roaming")
        return self


def activation_intent(payload: dict | None) -> dict:
    if payload is None:
        raise ValueError("Order is missing its NTN activation intent")
    service = payload["serviceOrderItem"][0]["service"]
    characteristics = {item["name"]: item["value"] for item in service["serviceCharacteristic"]}
    intent = ActivationIntent.model_validate({
        **characteristics, "priority": payload.get("priority"),
    })
    return intent.model_dump(mode="json", exclude_none=True)


def configuration_state_for(subscriber_state: str) -> str:
    """Map an NTN subscriber state to the internal service configuration state."""
    return "parked" if subscriber_state == "PARKED" else "configured"


def inventory_created_message(configuration_state: str) -> str:
    """Return the standard audit message when an inventory record is created."""
    label = "Parked" if configuration_state == "parked" else "Configured"
    return f"{label} service recorded; connectivity verification is unknown."


def ntn_drift_fields(intent: dict | None) -> dict[str, object]:
    """Extract normalized NTN subscriber/policy fields used for drift comparison."""
    if not intent:
        return {}
    allowed = intent.get("allowedRegions")
    routes = intent.get("roamingRoutes")
    fields: dict[str, object] = {
        "imsi": intent.get("imsi"),
        "msisdn": intent.get("msisdn"),
        "subscriberState": intent.get("subscriberState"),
        "apnName": intent.get("apnName"),
        "dataMode": intent.get("dataMode"),
        "qosTier": intent.get("qosTier"),
        "allowedRegions": sorted(allowed) if isinstance(allowed, list) else allowed,
    }
    if routes is not None:
        fields["roamingRoutes"] = sorted(routes) if isinstance(routes, list) else routes
    return fields
