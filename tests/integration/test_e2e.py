"""Testes de integração End-to-End (sem mocks) contra Docker Compose rodando localmente.

Execução:
    docker compose -f docker-compose.dev.yml up -d --build
    python -m pytest tests/integration -v -m integration
"""

import os
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

BASE_URL = os.getenv("E2E_API_URL", "http://localhost:8000")


def _wait_persisted(client: httpx.Client, tx_id: str, timeout: float = 12.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = client.get(f"/v1/transactions/{tx_id}")
        if resp.status_code == 200:
            return resp.json()
        time.sleep(0.4)
    pytest.fail(f"Transação {tx_id} não foi persistida pelo worker em {timeout}s.")


def _tx_payload(user_id: str, card_number: str, **overrides) -> dict:
    base = {
        "transaction_id": str(uuid.uuid4()),
        "user_id": user_id,
        "amount": 125.50,
        "currency": "BRL",
        "timestamp": datetime.now(UTC).isoformat(),
        "merchant": {"id": "merch_e2e", "category_code": 5411},
        "device": {
            "ip_address": "177.138.45.12",
            "device_id": f"dev_e2e_{uuid.uuid4().hex[:8]}",
            "location": {
                "latitude": -23.5505,
                "longitude": -46.6333,
                "city": "Sao Paulo",
                "country": "BR",
            },
        },
        "payment": {"method": "credit_card", "card_number": card_number},
    }
    base.update(overrides)
    return base


@pytest.mark.integration
def test_e2e_health_and_full_fraud_lifecycle():
    user_id = str(uuid.uuid4())
    suffix = str(uuid.uuid4().int)[-8:]
    card_num = f"4111 2222 {suffix[:4]} {suffix[4:]}"
    base_ts = datetime.now(UTC)

    with httpx.Client(base_url=BASE_URL, timeout=10.0) as client:
        # 1. Health
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "healthy"

        # 2. Transação aprovada + replay idempotente
        idem_key = f"e2e-idem-{uuid.uuid4()}"
        tx_ok = _tx_payload(user_id, card_num, timestamp=base_ts.isoformat())
        r1 = client.post(
            "/v1/transaction",
            json=tx_ok,
            headers={"Idempotency-Key": idem_key, "X-Correlation-ID": "e2e-corr-1"},
        )
        assert r1.status_code == 200
        assert r1.headers["X-Correlation-ID"] == "e2e-corr-1"
        body1 = r1.json()
        assert body1["status"] == "APPROVED"
        assert body1["risk_score"] == 0
        assert body1["idempotent_replay"] is False

        r2 = client.post("/v1/transaction", json=tx_ok, headers={"Idempotency-Key": idem_key})
        assert r2.status_code == 200
        assert r2.json()["idempotent_replay"] is True
        assert r2.json()["transaction_id"] == body1["transaction_id"]

        # 3. Viagem impossível (SP -> Tóquio em 5 minutos) -> REJECTED persistida com reasons
        tx_travel = _tx_payload(
            user_id,
            card_num,
            timestamp=(base_ts + timedelta(minutes=5)).isoformat(),
            device={
                "ip_address": "177.138.45.12",
                "device_id": f"dev_e2e_jp_{uuid.uuid4().hex[:6]}",
                "location": {
                    "latitude": 35.6762,
                    "longitude": 139.6503,
                    "city": "Tokyo",
                    "country": "JP",
                },
            },
        )
        r_travel = client.post("/v1/transaction", json=tx_travel)
        assert r_travel.status_code == 200
        assert r_travel.json()["status"] == "REJECTED"
        assert r_travel.json()["risk_score"] >= 80

        # 4. Verifica persistência assíncrona via Worker no PostgreSQL (incluindo índice parcial)
        persisted_ok = _wait_persisted(client, body1["transaction_id"])
        assert persisted_ok["status"] == "APPROVED"

        persisted_rej = _wait_persisted(client, tx_travel["transaction_id"])
        assert persisted_rej["status"] == "REJECTED"
        assert persisted_rej["risk_score"] >= 80
        assert len(persisted_rej["reasons"]) >= 1

        user_rejected = client.get(
            f"/v1/users/{user_id}/transactions", params={"status": "REJECTED"}
        )
        assert user_rejected.status_code == 200
        assert user_rejected.json()["total"] >= 1

        # 5. Blacklist via API (fail-fast sem enfileirar)
        bl_card = f"4999 8888 {suffix[:4]} {suffix[4:]}"
        bl_resp = client.post(
            "/v1/blacklist",
            json={"card_number": bl_card, "reason": "E2E test block", "ttl_seconds": 120},
        )
        assert bl_resp.status_code == 201
        bl_hash = bl_resp.json()["card_hash"]

        r_bl = client.post("/v1/transaction", json=_tx_payload(user_id, bl_card))
        assert r_bl.status_code == 200
        assert r_bl.json()["status"] == "REJECTED"
        assert r_bl.json()["queue_message_id"] is None

        del_resp = client.delete(f"/v1/blacklist/{bl_hash}")
        assert del_resp.status_code == 200
