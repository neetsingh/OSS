"""Pure-Python unit tests verifying all 10 OSS drift cases in inventory.drift."""

import unittest

from backend.inventory.drift import classify, evidence


def base_service(**overrides):
    row = {
        "id": "svc-1",
        "deviceId": "356938035643809",
        "state": "ACTIVE",
        "partnerId": "partner-1",
        "imsi": "999990123456789",
        "orderId": "order-1",
        "externalId": "ORD-1",
        "activationRef": "act-1",
        "serviceSpec": "NTN_IoT_NIDD_CFS",
        "subscriberState": "ACTIVE",
        "msisdn": "15551234567",
        "apnName": "oss.iot.nidd",
        "dataMode": "NIDD",
        "qosTier": "STANDARD",
        "allowedRegions": ["US", "CA", "IN"],
        "roamingRoutes": ["S6a", "S8", "SGd"],
    }
    row.update(overrides)
    return row


def base_activation(**overrides):
    return base_service(**overrides)


class DriftClassifierAllCasesTest(unittest.TestCase):
    def test_matching_records_and_order_independent_lists_have_no_drift(self):
        svc = base_service(allowedRegions=["US", "CA", "IN"], roamingRoutes=["S6a", "S8", "SGd"])
        act = base_activation(allowedRegions=["IN", "US", "CA"], roamingRoutes=["SGd", "S8", "S6a"])
        report = classify([svc], [act])
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["counts"], {
            "MISSING_IN_STUB": 0, "MISSING_IN_INVENTORY": 0, "STATE_MISMATCH": 0,
        })

    def test_case_1_subscriber_missing_in_stub(self):
        report = classify([base_service()], [])
        self.assertEqual(report["counts"]["MISSING_IN_STUB"], 1)
        self.assertEqual(report["findings"][0]["driftType"], "MISSING_IN_STUB")

    def test_case_2_subscriber_still_parked(self):
        act = base_activation(state="PARKED", subscriberState="PARKED")
        report = classify([base_service()], [act])
        self.assertEqual(report["counts"]["STATE_MISMATCH"], 1)
        finding = report["findings"][0]
        self.assertEqual(finding["reason"], "SUBSCRIBER_PARKED")
        self.assertEqual(finding["mismatchedFields"], ["subscriberState"])
        ev = evidence([base_service()], [act], report["findings"])
        self.assertEqual(len(ev[0]["activation"]), 1)
        self.assertEqual(ev[0]["activation"][0]["subscriberState"], "PARKED")

    def test_case_3_imsi_mismatch(self):
        report = classify([base_service()], [base_activation(imsi="999990123456780")])
        self.assertEqual(report["findings"][0]["driftType"], "STATE_MISMATCH")
        self.assertIn("imsi", report["findings"][0]["mismatchedFields"])

    def test_case_4_msisdn_mismatch(self):
        report = classify([base_service()], [base_activation(msisdn="15559999999")])
        self.assertEqual(report["findings"][0]["driftType"], "STATE_MISMATCH")
        self.assertEqual(report["findings"][0]["mismatchedFields"], ["msisdn"])

    def test_case_5_apn_binding_mismatch(self):
        report = classify([base_service()], [base_activation(apnName="oss.iot.ip")])
        self.assertEqual(report["findings"][0]["driftType"], "STATE_MISMATCH")
        self.assertEqual(report["findings"][0]["mismatchedFields"], ["apnName"])

    def test_case_6_data_mode_mismatch(self):
        report = classify([base_service()], [base_activation(dataMode="IP")])
        self.assertEqual(report["findings"][0]["driftType"], "STATE_MISMATCH")
        self.assertEqual(report["findings"][0]["mismatchedFields"], ["dataMode"])

    def test_case_7_qos_tier_mismatch(self):
        report = classify([base_service()], [base_activation(qosTier="PRIORITY")])
        self.assertEqual(report["findings"][0]["driftType"], "STATE_MISMATCH")
        self.assertEqual(report["findings"][0]["mismatchedFields"], ["qosTier"])

    def test_case_8_regional_policy_mismatch(self):
        report = classify([base_service()], [base_activation(allowedRegions=["US", "CA"])])
        self.assertEqual(report["findings"][0]["driftType"], "STATE_MISMATCH")
        self.assertEqual(report["findings"][0]["mismatchedFields"], ["allowedRegions"])

    def test_case_9_roaming_route_missing(self):
        report = classify([base_service()], [base_activation(roamingRoutes=["S6a", "S8"])])
        self.assertEqual(report["findings"][0]["driftType"], "STATE_MISMATCH")
        self.assertEqual(report["findings"][0]["mismatchedFields"], ["roamingRoutes"])

    def test_case_10_inventory_state_mismatch_missing_in_inventory(self):
        report = classify([base_service(state="PENDING")], [base_activation()])
        self.assertEqual(report["counts"]["MISSING_IN_INVENTORY"], 1)
        self.assertEqual(report["findings"][0]["driftType"], "MISSING_IN_INVENTORY")

    def test_legacy_minimal_records_remain_compatible(self):
        minimal_svc = {
            "id": "svc-1", "deviceId": "dev-1", "state": "ACTIVE", "partnerId": "p1",
            "imsi": "999", "orderId": "o1", "externalId": "e1", "activationRef": "a1", "serviceSpec": "spec",
        }
        minimal_act = dict(minimal_svc)
        self.assertEqual(classify([minimal_svc], [minimal_act])["findings"], [])


if __name__ == "__main__":
    unittest.main()
