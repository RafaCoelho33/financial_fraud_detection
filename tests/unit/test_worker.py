import json
import threading
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from app.db.dao.transaction_dao import TransactionDAO
from app.worker.consumer import (
    persist_transaction_record,
    process_message_batch,
    wait_for_queue_url,
)


def test_transaction_dao_create_handles_duplicate(make_tx_payload):
    payload = make_tx_payload()
    dao = TransactionDAO()
    dao._execute = MagicMock(return_value=None)
    result = dao.create(
        {
            "id": payload["transaction_id"],
            "user_id": payload["user_id"],
            "card_hash": "a" * 64,
            "amount": 150.0,
            "currency": "BRL",
            "latitude": -23.55,
            "longitude": -46.63,
            "status": "APPROVED",
            "risk_score": 0,
            "reasons": [],
            "timestamp": datetime.now(UTC),
        }
    )
    assert result["duplicate"] is True
    assert result["id"] == payload["transaction_id"]
    sql_used = dao._execute.call_args[0][0]
    assert "WITH ensure_user AS" in sql_used
    assert "ON CONFLICT (id) DO NOTHING" in sql_used


def test_persist_single_record_valid_and_invalid(make_tx_payload):
    payload = make_tx_payload()
    with patch("app.worker.consumer.transaction_dao") as mock_dao:
        mock_dao.create.return_value = {"id": payload["transaction_id"], "status": "REVIEW"}
        saved = persist_transaction_record(
            {**payload, "status": "REVIEW", "risk_score": 45, "reasons": ["Valor elevado"]}
        )
        assert saved["status"] == "REVIEW"
        tx_arg = mock_dao.create.call_args[0][0]
        assert tx_arg.risk_score == 45
        assert tx_arg.reasons == ["Valor elevado"]
        assert tx_arg.merchant.id == "merch_01"

    with pytest.raises(ValidationError):
        persist_transaction_record({**payload, "user_id": "invalid"})


def test_process_message_batch_persists_valid_and_marks_poison_pill(make_tx_payload):
    valid_body = {
        **make_tx_payload(),
        "status": "APPROVED",
        "risk_score": 0,
        "reasons": [],
    }
    messages = [
        {
            "MessageId": "m-1",
            "ReceiptHandle": "rh-1",
            "Body": json.dumps(valid_body),
            "MessageAttributes": {
                "correlation_id": {"DataType": "String", "StringValue": "corr-1"}
            },
        },
        {
            "MessageId": "m-poison",
            "ReceiptHandle": "rh-poison",
            "Body": "{invalid-json",
        },
    ]

    mock_sqs = MagicMock()
    mock_sqs.delete_message_batch.return_value = {"Successful": [{"Id": "0"}], "Failed": []}

    with patch("app.worker.consumer.transaction_dao.create_batch", return_value=1) as mock_batch:
        summary = process_message_batch(mock_sqs, "http://queue-url", messages)

    assert summary == {"persisted": 1, "poison": 1, "transient_errors": 0}
    mock_batch.assert_called_once()
    mock_sqs.delete_message_batch.assert_called_once_with(
        QueueUrl="http://queue-url",
        Entries=[{"Id": "0", "ReceiptHandle": "rh-1"}],
    )
    mock_sqs.change_message_visibility.assert_called_once_with(
        QueueUrl="http://queue-url",
        ReceiptHandle="rh-poison",
        VisibilityTimeout=0,
    )


def test_process_message_batch_keeps_messages_on_transient_db_error(make_tx_payload):
    valid_body = {**make_tx_payload(), "status": "APPROVED", "risk_score": 0}
    messages = [{"MessageId": "m-1", "ReceiptHandle": "rh-1", "Body": json.dumps(valid_body)}]
    mock_sqs = MagicMock()

    with patch(
        "app.worker.consumer.transaction_dao.create_batch",
        side_effect=RuntimeError("Postgres indisponível"),
    ):
        summary = process_message_batch(mock_sqs, "http://queue-url", messages)

    assert summary == {"persisted": 0, "poison": 0, "transient_errors": 1}
    mock_sqs.delete_message_batch.assert_not_called()


def test_wait_for_queue_url_stops_cleanly_on_signal():
    stop_event = threading.Event()
    stop_event.set()
    assert wait_for_queue_url("any-queue", stop_event) is None


def test_transaction_dao_create_batch_deduplicates_users_in_single_tx(make_tx_payload):
    user_id = "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"
    rec1 = {
        "id": make_tx_payload()["transaction_id"],
        "user_id": user_id,
        "card_hash": "a" * 64,
        "amount": 100.0,
        "latitude": -23.55,
        "longitude": -46.63,
    }
    rec2 = {
        "id": make_tx_payload()["transaction_id"],
        "user_id": user_id,
        "card_hash": "b" * 64,
        "amount": 200.0,
        "latitude": -23.55,
        "longitude": -46.63,
    }

    mock_cursor = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_cursor

    with (
        patch("app.db.dao.transaction_dao.get_cursor", return_value=mock_cm),
        patch("app.db.dao.transaction_dao.execute_values") as mock_exec_values,
    ):
        dao = TransactionDAO()
        count = dao.create_batch([rec1, rec2])

    assert count == 2
    assert mock_exec_values.call_count == 2
    user_rows = mock_exec_values.call_args_list[0][0][2]
    tx_rows = mock_exec_values.call_args_list[1][0][2]
    assert len(user_rows) == 1
    assert len(tx_rows) == 2


def test_transaction_dao_list_by_user_with_status_filter():
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = {"total": 1}
    mock_cursor.fetchall.return_value = [{"id": "tx-1", "status": "REJECTED"}]
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_cursor

    with patch("app.db.dao.transaction_dao.get_cursor", return_value=mock_cm):
        dao = TransactionDAO()
        total, items = dao.list_by_user(
            user_id="a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
            status="REJECTED",
            limit=10,
            offset=0,
        )

    assert total == 1
    assert items == [{"id": "tx-1", "status": "REJECTED"}]
    assert "status = %(status)s" in mock_cursor.execute.call_args_list[1][0][0]
