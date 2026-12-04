import uuid
from datetime import UTC, datetime

import fakeredis
import pytest


@pytest.fixture
def fake_redis():
    """Instância Redis em memória para testes unitários fiéis de pipeline, MGET e Sorted Set."""
    server = fakeredis.FakeServer()
    client = fakeredis.FakeRedis(server=server, decode_responses=True)
    yield client
    client.flushall()
    client.close()


@pytest.fixture
def make_tx_payload():
    def _factory(**overrides):
        payload = {
            "transaction_id": str(uuid.uuid4()),
            "user_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
            "amount": 150.00,
            "currency": "BRL",
            "timestamp": datetime.now(UTC).isoformat(),
            "merchant": {"id": "merch_01", "category_code": 5411},
            "device": {
                "ip_address": "192.168.1.1",
                "device_id": "dev_phone_01",
                "location": {
                    "latitude": -23.5505,
                    "longitude": -46.6333,
                    "city": "Sao Paulo",
                    "country": "BR",
                },
            },
            "payment": {
                "method": "credit_card",
                "card_number": "1234 5678 9012 3456",
            },
        }
        payload.update(overrides)
        return payload

    return _factory
