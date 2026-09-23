import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from fastapi.testclient import TestClient

from app.main import app
from app.schemas.transaction import TransactionSchema
from app.services.geo import calculate_haversine_distance, check_impossible_travel

class TestFraudDetectionAPI(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    @patch("app.main.check_db_connection", return_value=True)
    def test_health_check_endpoint(self, mock_db):
        """Testa o endpoint de integridade /health."""
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "healthy")
        self.assertEqual(data["services"]["database"], "connected")

    def test_transaction_schema_masking_and_hashing(self):
        """Testa mascaramento do cartao e geracao deterministica do hash SHA-256."""
        payload = {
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
        schema = TransactionSchema(**payload)
        self.assertEqual(schema.payment.card_number, "****3456")
        self.assertEqual(len(schema.payment.card_hash), 64)
        self.assertIsNotNone(schema.transaction_id)

    def test_haversine_distance(self):
        """Calcula a distancia geofisica entre Sao Paulo e Rio de Janeiro (~357 km)."""
        sp_lat, sp_lon = -23.5505, -46.6333
        rj_lat, rj_lon = -22.9068, -43.1729
        distance = calculate_haversine_distance(sp_lat, sp_lon, rj_lat, rj_lon)
        self.assertTrue(350.0 < distance < 370.0)

    def test_impossible_travel_detection(self):
        """Valida deteccao de viagem impossivel (> 1000 km/h)."""
        last_tx = {
            "latitude": -23.5505,
            "longitude": -46.6333,
            "timestamp": "2026-08-07T12:00:00Z"
        }
        # 5 minutos depois em Nova York (~7600 km de distancia)
        current_tx = {
            "latitude": 40.7128,
            "longitude": -74.0060,
            "timestamp": "2026-08-07T12:05:00Z"
        }
        is_impossible, distance, speed = check_impossible_travel(last_tx, current_tx)
        self.assertTrue(is_impossible)
        self.assertGreater(distance, 7000.0)
        self.assertGreater(speed, 1000.0)

if __name__ == "__main__":
    unittest.main()
