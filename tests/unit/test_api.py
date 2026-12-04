import uuid
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from app.main import app
from app.services import sqs as sqs_service

client = TestClient(app)


def test_health_check_states():
    with (
        patch("app.main.check_redis_connection", return_value=True),
        patch("app.main.check_sqs_connection", return_value=True),
        patch("app.main.check_db_connection", return_value=True),
    ):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "healthy"

    # Apenas DB fora -> 200 degraded (Write-Behind continua operando)
    with (
        patch("app.main.check_redis_connection", return_value=True),
        patch("app.main.check_sqs_connection", return_value=True),
        patch("app.main.check_db_connection", return_value=False),
    ):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "degraded"
        assert resp.json()["services"]["database"] == "disconnected"

    # Redis ou SQS fora -> 503 unhealthy
    with (
        patch("app.main.check_redis_connection", return_value=False),
        patch("app.main.check_sqs_connection", return_value=True),
        patch("app.main.check_db_connection", return_value=True),
    ):
        resp = client.get("/health")
        assert resp.status_code == 503
        assert resp.json()["status"] == "unhealthy"


def test_correlation_id_header():
    with (
        patch("app.main.check_redis_connection", return_value=True),
        patch("app.main.check_db_connection", return_value=True),
        patch("app.main.check_sqs_connection", return_value=True),
    ):
        resp = client.get("/health", headers={"X-Correlation-ID": "corr-test-123"})
        assert resp.status_code == 200
        assert resp.headers["X-Correlation-ID"] == "corr-test-123"


def test_transaction_approved_review_rejected_and_idempotency(fake_redis, make_tx_payload):
    with (
        patch("app.services.fraud_detector.get_redis_client", return_value=fake_redis),
        patch("app.services.idempotency.get_redis_client", return_value=fake_redis),
        patch("app.main.send_transaction_to_queue", return_value="msg-sqs-1") as sqs,
    ):
        payload = make_tx_payload(amount=180.00)
        resp1 = client.post(
            "/v1/transaction",
            json=payload,
            headers={"Idempotency-Key": "idem-abc-1"},
        )
        assert resp1.status_code == 200
        body1 = resp1.json()
        assert body1["status"] == "APPROVED"
        assert body1["risk_score"] == 0
        assert body1["queue_message_id"] == "msg-sqs-1"
        assert body1["idempotent_replay"] is False
        assert sqs.call_count == 1

        # Retry com mesmo Idempotency-Key retorna do cache sem chamar SQS novamente
        resp2 = client.post(
            "/v1/transaction",
            json=payload,
            headers={"Idempotency-Key": "idem-abc-1"},
        )
        assert resp2.status_code == 200
        body2 = resp2.json()
        assert body2["transaction_id"] == body1["transaction_id"]
        assert body2["idempotent_replay"] is True
        assert sqs.call_count == 1

        # Valor alto dispara REVIEW com HTTP 200 e enfileira no SQS
        high_payload = make_tx_payload(amount=7500.00)
        resp_rev = client.post("/v1/transaction", json=high_payload)
        assert resp_rev.status_code == 200
        assert resp_rev.json()["status"] == "REVIEW"
        assert resp_rev.json()["risk_score"] == 45
        assert sqs.call_count == 2


def test_blacklist_endpoints_and_fail_fast_flow(fake_redis, make_tx_payload):
    with (
        patch("app.services.blacklist.get_redis_client", return_value=fake_redis),
        patch("app.services.fraud_detector.get_redis_client", return_value=fake_redis),
        patch("app.main.send_transaction_to_queue") as mock_sqs,
    ):
        create_resp = client.post(
            "/v1/blacklist",
            json={
                "card_number": "1234 5678 9012 3456",
                "reason": "Suspeita de clonagem",
                "ttl_seconds": 600,
            },
        )
        assert create_resp.status_code == 201
        card_hash = create_resp.json()["card_hash"]
        assert create_resp.json()["blacklisted"] is True

        get_resp = client.get(f"/v1/blacklist/{card_hash}")
        assert get_resp.status_code == 200
        assert get_resp.json()["reason"] == "Suspeita de clonagem"

        # Transação com cartão bloqueado retorna 200 REJECTED sem publicar no SQS
        tx_resp = client.post("/v1/transaction", json=make_tx_payload())
        assert tx_resp.status_code == 200
        tx_body = tx_resp.json()
        assert tx_body["status"] == "REJECTED"
        assert tx_body["risk_score"] == 100
        assert tx_body["queue_message_id"] is None
        mock_sqs.assert_not_called()

        del_resp = client.delete(f"/v1/blacklist/{card_hash}")
        assert del_resp.status_code == 200
        assert del_resp.json()["removed"] is True

        del_again = client.delete(f"/v1/blacklist/{card_hash}")
        assert del_again.status_code == 404


def test_transaction_audit_query_endpoints():
    tx_id = str(uuid.uuid4())
    user_id = str(uuid.uuid4())
    sample_row = {
        "id": tx_id,
        "user_id": user_id,
        "card_hash": "a" * 64,
        "amount": Decimal("250.00"),
        "currency": "BRL",
        "latitude": -23.55,
        "longitude": -46.63,
        "status": "REJECTED",
        "risk_score": 85,
        "reasons": ["Viagem impossível detectada"],
        "merchant_id": "merch_01",
        "merchant_category_code": 5411,
        "device_id": "dev_01",
        "metadata": {"city": "Sao Paulo"},
        "timestamp": datetime.now(UTC),
    }

    with (
        patch("app.main.transaction_dao.get_by_id", return_value=sample_row),
        patch(
            "app.main.transaction_dao.list_by_user",
            return_value=(1, [sample_row]),
        ),
    ):
        resp_one = client.get(f"/v1/transactions/{tx_id}")
        assert resp_one.status_code == 200
        assert resp_one.json()["risk_score"] == 85

        resp_list = client.get(f"/v1/users/{user_id}/transactions", params={"status": "REJECTED"})
        assert resp_list.status_code == 200
        assert resp_list.json()["total"] == 1
        assert resp_list.json()["items"][0]["id"] == tx_id

    with patch("app.main.transaction_dao.get_by_id", return_value=None):
        resp_missing = client.get(f"/v1/transactions/{uuid.uuid4()}")
        assert resp_missing.status_code == 404


def test_api_sanitizes_500_and_validates_422(fake_redis, make_tx_payload):
    bad_resp = client.post("/v1/transaction", json=make_tx_payload(user_id="invalid-uuid"))
    assert bad_resp.status_code == 422

    with (
        patch("app.services.fraud_detector.get_redis_client", return_value=fake_redis),
        patch(
            "app.main.send_transaction_to_queue",
            side_effect=RuntimeError("SQS credentials leak"),
        ),
    ):
        resp = client.post("/v1/transaction", json=make_tx_payload())
        assert resp.status_code == 500
        assert "SQS credentials leak" not in resp.json()["detail"]


def test_sqs_get_queue_url_auto_creates_only_on_nonexistent_in_dev():
    sqs_service.get_queue_url.cache_clear()
    mock_client = MagicMock()
    non_existent = ClientError(
        {"Error": {"Code": "AWS.SimpleQueueService.NonExistentQueue", "Message": "Not found"}},
        "GetQueueUrl",
    )
    mock_client.get_queue_url.side_effect = non_existent
    mock_client.create_queue.return_value = {"QueueUrl": "http://localhost:4566/000000000000/q"}

    with patch("app.services.sqs.get_sqs_client", return_value=mock_client):
        url1 = sqs_service.get_queue_url(allow_create=True)
        url2 = sqs_service.get_queue_url(allow_create=True)
        assert url1 == "http://localhost:4566/000000000000/q"
        assert url2 == url1
        mock_client.create_queue.assert_called_once()

    sqs_service.get_queue_url.cache_clear()


def test_sqs_send_transaction_propagates_correlation_id():
    mock_client = MagicMock()
    mock_client.send_message.return_value = {"MessageId": "msg-corr-1"}

    with (
        patch("app.services.sqs.get_sqs_client", return_value=mock_client),
        patch("app.services.sqs.get_queue_url", return_value="http://queue"),
    ):
        msg_id = sqs_service.send_transaction_to_queue({"id": "tx-1"}, correlation_id="corr-xyz")

    assert msg_id == "msg-corr-1"
    kwargs = mock_client.send_message.call_args.kwargs
    assert kwargs["MessageAttributes"]["correlation_id"]["StringValue"] == "corr-xyz"


def test_blacklist_returns_503_when_redis_fails():
    from redis.exceptions import RedisError

    with patch("app.services.blacklist.get_redis_client", side_effect=RedisError("down")):
        resp = client.get(f"/v1/blacklist/{'a' * 64}")
        assert resp.status_code == 503
