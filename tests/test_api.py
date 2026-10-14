import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from app.main import app
from app.schemas.transaction import TransactionSchema
from app.services.geo import calculate_haversine_distance, check_impossible_travel
from app.db.dao.user_dao import UserDAO
from app.worker.consumer import persist_transaction_record

class TestFraudDetectionAPI(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.valid_payload = {
            "transaction_id": "c9bf9e57-1685-4c89-bafb-ff5af830be8a",
            "user_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
            "amount": 150.00,
            "currency": "BRL",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "merchant": {"id": "merch_01", "category_code": 5411},
            "device": {
                "ip_address": "192.168.1.1",
                "device_id": "dev_phone_01",
                "location": {
                    "latitude": -23.5505,
                    "longitude": -46.6333,
                    "city": "Sao Paulo",
                    "country": "BR"
                }
            },
            "payment": {
                "method": "credit_card",
                "card_number": "1234 5678 9012 3456"
            }
        }

    @patch("app.main.check_db_connection", return_value=True)
    def test_health_check_endpoint(self, mock_db):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "healthy")
        self.assertEqual(data["services"]["database"], "connected")

    def test_transaction_schema_masking_and_hashing(self):
        schema = TransactionSchema(**self.valid_payload)
        self.assertEqual(schema.payment.card_number, "****3456")
        self.assertEqual(len(schema.payment.card_hash), 64)
        self.assertIsNotNone(schema.transaction_id)

    def test_haversine_distance(self):
        sp_lat, sp_lon = -23.5505, -46.6333
        rj_lat, rj_lon = -22.9068, -43.1729
        distance = calculate_haversine_distance(sp_lat, sp_lon, rj_lat, rj_lon)
        self.assertTrue(350.0 < distance < 370.0)

    def test_impossible_travel_detection(self):
        last_tx = {
            "latitude": -23.5505,
            "longitude": -46.6333,
            "timestamp": "2026-08-07T12:00:00Z"
        }
        current_tx = {
            "latitude": 40.7128,
            "longitude": -74.0060,
            "timestamp": "2026-08-07T12:05:00Z"
        }
        is_impossible, distance, speed = check_impossible_travel(last_tx, current_tx)
        self.assertTrue(is_impossible)
        self.assertGreater(distance, 7000.0)
        self.assertGreater(speed, 1000.0)

    @patch("app.main.send_transaction_to_queue")
    @patch("app.services.fraud_detector.get_redis_client")
    def test_receive_transaction_approved(self, mock_get_redis, mock_send_queue):
        mock_redis = MagicMock()
        mock_redis.get.return_value = None
        mock_redis.incr.return_value = 1
        mock_get_redis.return_value = mock_redis
        mock_send_queue.return_value = "msg-sqs-12345"

        response = self.client.post("/v1/transaction", json=self.valid_payload)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "APPROVED")
        self.assertTrue(data["is_valid"])
        self.assertEqual(data["queue_message_id"], "msg-sqs-12345")

        mock_send_queue.assert_called_once()
        enqueued_payload = mock_send_queue.call_args[0][0]
        self.assertEqual(enqueued_payload["status"], "APPROVED")
        self.assertTrue(enqueued_payload["is_valid"])

    @patch("app.main.send_transaction_to_queue")
    @patch("app.services.fraud_detector.get_redis_client")
    def test_receive_transaction_rejected_blacklist(self, mock_get_redis, mock_send_queue):
        mock_redis = MagicMock()
        mock_redis.get.side_effect = lambda k: "1" if "blacklist:" in k else None
        mock_redis.incr.return_value = 1
        mock_get_redis.return_value = mock_redis
        mock_send_queue.return_value = "msg-sqs-rejected-1"

        response = self.client.post("/v1/transaction", json=self.valid_payload)
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertEqual(data["status"], "REJECTED")
        self.assertFalse(data["is_valid"])
        self.assertTrue(any("blacklist" in r.lower() for r in data["reasons"]))

        mock_send_queue.assert_called_once()
        enqueued_payload = mock_send_queue.call_args[0][0]
        self.assertEqual(enqueued_payload["status"], "REJECTED")

    @patch("app.main.send_transaction_to_queue")
    @patch("app.services.fraud_detector.get_redis_client")
    def test_receive_transaction_rejected_frequency(self, mock_get_redis, mock_send_queue):
        mock_redis = MagicMock()
        mock_redis.get.return_value = None
        mock_redis.incr.return_value = 5
        mock_get_redis.return_value = mock_redis
        mock_send_queue.return_value = "msg-sqs-rejected-2"

        response = self.client.post("/v1/transaction", json=self.valid_payload)
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertEqual(data["status"], "REJECTED")
        self.assertFalse(data["is_valid"])
        self.assertTrue(any("frequência" in r.lower() for r in data["reasons"]))

        mock_send_queue.assert_called_once()
        enqueued_payload = mock_send_queue.call_args[0][0]
        self.assertEqual(enqueued_payload["status"], "REJECTED")

    @patch("app.main.send_transaction_to_queue")
    @patch("app.services.fraud_detector.get_redis_client")
    def test_receive_transaction_rejected_impossible_travel(self, mock_get_redis, mock_send_queue):
        mock_redis = MagicMock()
        last_tx = {
            "latitude": 35.6762,
            "longitude": 139.6503,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
        mock_redis.get.side_effect = lambda k: json.dumps(last_tx) if "last_tx:" in k else None
        mock_redis.incr.return_value = 1
        mock_get_redis.return_value = mock_redis
        mock_send_queue.return_value = "msg-sqs-rejected-3"

        response = self.client.post("/v1/transaction", json=self.valid_payload)
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertEqual(data["status"], "REJECTED")
        self.assertFalse(data["is_valid"])
        self.assertTrue(any("viagem impossível" in r.lower() for r in data["reasons"]))

    @patch("app.worker.consumer.transaction_dao")
    @patch("app.worker.consumer.user_dao")
    def test_worker_persist_transaction_record(self, mock_user_dao, mock_tx_dao):
        mock_user_dao.get_or_create.return_value = {"id": self.valid_payload["user_id"]}
        mock_tx_dao.create.return_value = {
            "id": self.valid_payload["transaction_id"],
            "status": "APPROVED"
        }

        msg_body = dict(self.valid_payload)
        msg_body["status"] = "APPROVED"

        result = persist_transaction_record(msg_body)
        mock_user_dao.get_or_create.assert_called_once_with(self.valid_payload["user_id"])
        mock_tx_dao.create.assert_called_once()
        self.assertEqual(result["status"], "APPROVED")

    @patch("app.db.dao.user_dao.get_redis_client")
    def test_user_dao_get_by_id_cache_hit(self, mock_get_redis):
        user_id = "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"
        cached_user = {"id": user_id, "name": "Usuario Cache"}
        mock_redis = MagicMock()
        mock_redis.get.return_value = json.dumps(cached_user)
        mock_get_redis.return_value = mock_redis

        user_dao = UserDAO()
        user_dao._execute_query = MagicMock()

        user = user_dao.get_by_id(user_id)
        self.assertEqual(user, cached_user)
        user_dao._execute_query.assert_not_called()
        mock_redis.get.assert_called_once_with(f"user:cache:{user_id}")

    @patch("app.db.dao.user_dao.get_redis_client")
    def test_user_dao_get_by_id_cache_miss_populates_cache(self, mock_get_redis):
        user_id = "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"
        db_user = {"id": user_id, "name": "Usuario DB"}
        mock_redis = MagicMock()
        mock_redis.get.return_value = None
        mock_get_redis.return_value = mock_redis

        user_dao = UserDAO()
        user_dao._execute_query = MagicMock(return_value=db_user)

        user = user_dao.get_by_id(user_id)
        self.assertEqual(user, db_user)
        user_dao._execute_query.assert_called_once()
        mock_redis.set.assert_called_once_with(f"user:cache:{user_id}", json.dumps(db_user, default=str), ex=86400)

    @patch("app.db.dao.user_dao.get_redis_client")
    def test_user_dao_redis_failure_falls_back_to_db(self, mock_get_redis):
        user_id = "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"
        db_user = {"id": user_id, "name": "Usuario DB"}
        mock_redis = MagicMock()
        mock_redis.get.side_effect = Exception("Redis indisponivel")
        mock_get_redis.return_value = mock_redis

        user_dao = UserDAO()
        user_dao._execute_query = MagicMock(return_value=db_user)

        user = user_dao.get_by_id(user_id)
        self.assertEqual(user, db_user)
        user_dao._execute_query.assert_called_once()

if __name__ == "__main__":
    unittest.main()
