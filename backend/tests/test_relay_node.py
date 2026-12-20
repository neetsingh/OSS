import unittest
from unittest.mock import patch

from kafka.errors import KafkaError

from backend.orders.relay import broker_node


class RelayNodeTest(unittest.TestCase):
    @patch("backend.orders.relay.messaging.describe_broker_node", return_value="kafka-1@kafka")
    def test_selects_node_for_this_connection(self, describe):
        self.assertEqual(broker_node(object()), "kafka-1@kafka")
        describe.assert_called_once()

    @patch("backend.orders.relay.messaging.describe_broker_node", side_effect=KafkaError("unavailable"))
    def test_metadata_failure_does_not_stop_relay(self, _describe):
        with self.assertLogs("backend.orders.relay", level="WARNING"):
            self.assertIsNone(broker_node(object()))


if __name__ == "__main__":
    unittest.main()
