import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError
from redis.exceptions import RedisError

from app.core.config import Settings
from app.schemas.transaction import BlacklistCreateRequest, TransactionSchema, hash_card_number
from app.services.blacklist import BlacklistService
from app.services.fraud_detector import evaluate_transaction
from app.services.geo import calculate_haversine_distance, check_impossible_travel
from app.services.rules import EvaluationContext, evaluate_rules


def test_schema_hmac_masking_and_decimal(make_tx_payload):
    payload = make_tx_payload(amount=250.75)
    schema = TransactionSchema(**payload)

    assert schema.payment.card_number == "****3456"
    assert len(schema.payment.card_hash) == 64
    assert schema.amount == Decimal("250.75")

    # Round-trip preserva hash HMAC já computado
    round_trip = TransactionSchema(**schema.model_dump(mode="json"))
    assert round_trip.payment.card_hash == schema.payment.card_hash
    assert round_trip.payment.card_number == "****3456"


def test_schema_validation_errors(make_tx_payload):
    with pytest.raises(ValidationError):
        TransactionSchema(**make_tx_payload(user_id="not-a-uuid"))

    with pytest.raises(ValidationError):
        TransactionSchema(**make_tx_payload(transaction_id="bad-tx-id"))

    with pytest.raises(ValidationError):
        TransactionSchema(**make_tx_payload(currency="brl"))

    with pytest.raises(ValidationError):
        TransactionSchema(**make_tx_payload(amount=-10))

    bad_geo = make_tx_payload()
    bad_geo["device"]["location"]["latitude"] = 95.0
    with pytest.raises(ValidationError):
        TransactionSchema(**bad_geo)

    with pytest.raises(ValidationError):
        TransactionSchema(
            **make_tx_payload(payment={"method": "credit_card", "card_number": "123"})
        )

    with pytest.raises(ValidationError):
        TransactionSchema(**make_tx_payload(payment={"method": "pix"}))


def test_haversine_and_impossible_travel_naive_vs_aware():
    distance = calculate_haversine_distance(-23.5505, -46.6333, -22.9068, -43.1729)
    assert 350.0 < distance < 370.0

    last_tx = {"latitude": -23.5505, "longitude": -46.6333, "timestamp": "2026-08-07T12:00:00"}
    current_tx = {"latitude": 40.7128, "longitude": -74.0060, "timestamp": "2026-08-07T12:05:00Z"}
    res = check_impossible_travel(last_tx, current_tx)
    assert res.is_impossible is True
    assert res.distance_km > 7000.0
    assert res.speed_kmh > 1000.0


def test_rules_score_classification_and_combinations(make_tx_payload):
    tx_normal = TransactionSchema(**make_tx_payload(amount=100.00))
    res_ok = evaluate_rules(
        EvaluationContext(transaction=tx_normal, tx_count_in_window=1, distinct_cards_on_device=1)
    )
    assert res_ok.status == "APPROVED"
    assert res_ok.risk_score == 0
    assert res_ok.is_valid is True

    # Apenas valor alto -> REVIEW (45)
    tx_high = TransactionSchema(**make_tx_payload(amount=6000.00))
    res_review = evaluate_rules(
        EvaluationContext(transaction=tx_high, tx_count_in_window=1, distinct_cards_on_device=1)
    )
    assert res_review.status == "REVIEW"
    assert res_review.risk_score == 45
    assert [h.code for h in res_review.hits] == ["HIGH_AMOUNT"]

    # Valor alto (45) + MCC alto risco (40) -> REJECTED (85)
    tx_combo = TransactionSchema(
        **make_tx_payload(amount=6000.00, merchant={"id": "m_crypto", "category_code": 6051})
    )
    res_reject = evaluate_rules(
        EvaluationContext(transaction=tx_combo, tx_count_in_window=1, distinct_cards_on_device=1)
    )
    assert res_reject.status == "REJECTED"
    assert res_reject.risk_score == 85
    assert {h.code for h in res_reject.hits} == {"HIGH_AMOUNT", "HIGH_RISK_MCC"}


def test_amount_anomaly_against_historical_average(make_tx_payload):
    tx = TransactionSchema(**make_tx_payload(amount=900.00))
    ctx = EvaluationContext(
        transaction=tx,
        card_stats={"count": 5, "avg_amount": 150.0},
        tx_count_in_window=1,
        distinct_cards_on_device=1,
    )
    res = evaluate_rules(ctx)
    assert res.status == "REVIEW"
    assert [h.code for h in res.hits] == ["AMOUNT_ANOMALY"]


def test_evaluate_transaction_sliding_window_and_device_ring(fake_redis, make_tx_payload):
    with patch("app.services.fraud_detector.get_redis_client", return_value=fake_redis):
        # 3 transações aprovadas dentro da janela deslizante
        for _ in range(3):
            tx = TransactionSchema(**make_tx_payload())
            res = evaluate_transaction(tx)
            assert res.status == "APPROVED"

        # 4ª transação no mesmo minuto dispara HIGH_FREQUENCY -> REJECTED (80)
        tx_burst = TransactionSchema(**make_tx_payload())
        res_burst = evaluate_transaction(tx_burst)
        assert res_burst.status == "REJECTED"
        assert res_burst.risk_score >= 80
        assert any(h.code == "HIGH_FREQUENCY" for h in res_burst.hits)

        # Device ring: 3 cartões distintos no mesmo device_id -> REVIEW (50)
        cards = ["5111 0000 0000 0001", "5111 0000 0000 0002", "5111 0000 0000 0003"]
        results = []
        for card in cards:
            p = make_tx_payload(payment={"method": "credit_card", "card_number": card})
            p["device"]["device_id"] = "shared_bot_device"
            results.append(evaluate_transaction(TransactionSchema(**p)))

        assert results[0].status == "APPROVED"
        assert results[1].status == "APPROVED"
        assert results[2].status == "REVIEW"
        assert any(h.code == "DEVICE_CARD_RING" for h in results[2].hits)


def test_evaluate_transaction_blacklist_fail_fast_and_corrupt_last_tx(fake_redis, make_tx_payload):
    with (
        patch("app.services.fraud_detector.get_redis_client", return_value=fake_redis),
        patch("app.services.blacklist.get_redis_client", return_value=fake_redis),
    ):
        _, card_hash = hash_card_number("1234 5678 9012 3456")
        BlacklistService.add(BlacklistCreateRequest(card_hash=card_hash, reason="Cartão clonado"))

        tx = TransactionSchema(**make_tx_payload())
        res = evaluate_transaction(tx)
        assert res.blacklisted is True
        assert res.status == "REJECTED"
        assert res.risk_score == 100
        # Fail-fast não cria janela de frequência
        assert fake_redis.exists(f"tx_window:{card_hash}") == 0

    # JSON corrompido em last_tx é tratado com resiliência
    fake_redis.flushall()
    _, card_hash = hash_card_number("1234 5678 9012 3456")
    fake_redis.set(f"last_tx:{card_hash}", "{corrupt-json")
    with patch("app.services.fraud_detector.get_redis_client", return_value=fake_redis):
        res = evaluate_transaction(TransactionSchema(**make_tx_payload()))
        assert res.status == "APPROVED"


def test_out_of_order_timestamp_does_not_overwrite_newer_last_tx(fake_redis, make_tx_payload):
    newer_ts = datetime(2026, 10, 10, 15, 0, 0, tzinfo=UTC)
    older_ts = newer_ts - timedelta(hours=2)

    with patch("app.services.fraud_detector.get_redis_client", return_value=fake_redis):
        tx_newer = TransactionSchema(**make_tx_payload(timestamp=newer_ts.isoformat()))
        assert evaluate_transaction(tx_newer).status == "APPROVED"

        tx_older = TransactionSchema(**make_tx_payload(timestamp=older_ts.isoformat()))
        assert evaluate_transaction(tx_older).status == "APPROVED"

        saved_last_tx = json.loads(fake_redis.get(f"last_tx:{tx_newer.payment.card_hash}"))
        assert saved_last_tx["timestamp"] == newer_ts.isoformat()


def test_redis_unavailable_respects_fail_open_policy(make_tx_payload):
    broken_redis = MagicMock()
    broken_redis.mget.side_effect = RedisError("Redis timeout")
    tx = TransactionSchema(**make_tx_payload())

    with patch("app.services.fraud_detector.get_redis_client", return_value=broken_redis):
        res_safe = evaluate_transaction(tx, cfg=Settings(FRAUD_FAIL_OPEN=False))
        assert res_safe.status == "REVIEW"
        assert res_safe.redis_degraded is True
        assert [h.code for h in res_safe.hits] == ["REDIS_UNAVAILABLE"]

        res_open = evaluate_transaction(tx, cfg=Settings(FRAUD_FAIL_OPEN=True))
        assert res_open.status == "APPROVED"
        assert res_open.redis_degraded is True
        assert res_open.risk_score == 0


def test_evaluate_transaction_simultaneous_impossible_travel(fake_redis, make_tx_payload):
    now = datetime.now(UTC)
    with patch("app.services.fraud_detector.get_redis_client", return_value=fake_redis):
        tx_sp = TransactionSchema(**make_tx_payload(timestamp=now.isoformat()))
        assert evaluate_transaction(tx_sp).status == "APPROVED"

        tokyo_payload = make_tx_payload(timestamp=(now + timedelta(seconds=3)).isoformat())
        tokyo_payload["device"]["location"] = {
            "latitude": 35.6762,
            "longitude": 139.6503,
            "city": "Tokyo",
            "country": "JP",
        }
        res = evaluate_transaction(TransactionSchema(**tokyo_payload))
        assert res.status == "REJECTED"
        assert res.risk_score >= 85
        assert any(h.code == "IMPOSSIBLE_TRAVEL" for h in res.hits)
        assert any("locais simultâneos" in r for r in res.reasons)
