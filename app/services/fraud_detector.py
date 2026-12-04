import json
import logging
import time
from collections.abc import Sequence
from typing import Any

from redis.exceptions import RedisError

from app.core.config import Settings, settings
from app.core.redis import get_redis_client
from app.schemas.transaction import TransactionSchema
from app.services.geo import parse_timestamp
from app.services.rules import (
    DEFAULT_RULES,
    EvaluationContext,
    EvaluationResult,
    RuleFn,
    RuleHit,
    evaluate_rules,
)

logger = logging.getLogger(__name__)


def _safe_json_loads(raw: str | None, key_label: str) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except (ValueError, TypeError) as exc:
        logger.warning("Payload JSON inválido em cache Redis (%s): %s", key_label, exc)
        return None


def _parse_blacklist_reason(raw: str | None) -> tuple[bool, str | None]:
    if not raw:
        return False, None
    parsed = _safe_json_loads(raw, "blacklist")
    if parsed is not None:
        return True, parsed.get("reason")
    return True, None


def _build_redis_degraded_result(cfg: Settings) -> EvaluationResult:
    if cfg.FRAUD_FAIL_OPEN:
        return EvaluationResult(
            status="APPROVED",
            is_valid=True,
            risk_score=0,
            blacklisted=False,
            hits=[],
            redis_degraded=True,
        )

    return EvaluationResult(
        status="REVIEW",
        is_valid=False,
        risk_score=cfg.FRAUD_REVIEW_THRESHOLD,
        blacklisted=False,
        hits=[
            RuleHit(
                code="REDIS_UNAVAILABLE",
                reason="Cache antifraude indisponível; transação encaminhada para revisão manual.",
                weight=cfg.FRAUD_REVIEW_THRESHOLD,
            )
        ],
        redis_degraded=True,
    )


def _should_update_last_tx(last_tx: dict[str, Any] | None, current_ts_iso: str) -> bool:
    if not last_tx or not last_tx.get("timestamp"):
        return True
    try:
        return parse_timestamp(current_ts_iso) >= parse_timestamp(last_tx["timestamp"])
    except ValueError:
        return True


def _update_approved_state(
    redis_client: Any,
    card_hash: str,
    last_tx: dict[str, Any] | None,
    card_stats: dict[str, Any] | None,
    current_geo: dict[str, Any],
    amount: float,
    cfg: Settings,
) -> None:
    """Atualiza last_tx (sem sobrescrever eventos mais recentes) e média móvel em 1 RTT."""
    prev_count = int((card_stats or {}).get("count", 0))
    prev_avg = float((card_stats or {}).get("avg_amount", 0.0))
    new_count = prev_count + 1
    new_avg = round(((prev_avg * prev_count) + amount) / new_count, 2)

    try:
        pipe = redis_client.pipeline(transaction=False)
        if _should_update_last_tx(last_tx, current_geo["timestamp"]):
            pipe.set(
                f"last_tx:{card_hash}",
                json.dumps(current_geo),
                ex=cfg.FRAUD_LAST_TX_TTL_SECONDS,
            )
        pipe.set(
            f"card_stats:{card_hash}",
            json.dumps({"count": new_count, "avg_amount": new_avg}),
            ex=cfg.FRAUD_CARD_STATS_TTL_SECONDS,
        )
        pipe.execute()
    except RedisError as exc:
        logger.error("Erro ao atualizar estado no Redis após aprovação: %s", exc)


def evaluate_transaction(
    transaction: TransactionSchema,
    rules: Sequence[RuleFn] = DEFAULT_RULES,
    cfg: Settings = settings,
) -> EvaluationResult:
    """Avalia uma transação em tempo real via Redis com Risk Score (0-100) e mínimo de RTTs."""
    card_hash = transaction.payment.card_hash
    tx_id = transaction.transaction_id

    if not card_hash:
        return EvaluationResult(
            status="REJECTED",
            is_valid=False,
            risk_score=100,
            blacklisted=False,
            hits=[
                RuleHit(
                    code="MISSING_CARD_HASH",
                    reason="Identificador de cartão (card_hash) não fornecido.",
                    weight=100,
                    short_circuit=True,
                )
            ],
        )

    redis_client = get_redis_client()
    blacklist_key = f"blacklist:card:{card_hash}"
    last_tx_key = f"last_tx:{card_hash}"
    stats_key = f"card_stats:{card_hash}"

    # RTT 1: Leitura em lote de blacklist + last_tx + card_stats
    try:
        raw_blacklist, raw_last_tx, raw_stats = redis_client.mget(
            [blacklist_key, last_tx_key, stats_key]
        )
    except RedisError as exc:
        logger.error("Redis indisponível na leitura inicial (tx_id=%s): %s", tx_id, exc)
        return _build_redis_degraded_result(cfg)

    is_blacklisted, blacklist_reason = _parse_blacklist_reason(raw_blacklist)
    if is_blacklisted:
        ctx = EvaluationContext(
            transaction=transaction,
            blacklisted=True,
            blacklist_reason=blacklist_reason,
        )
        result = evaluate_rules(ctx, rules=rules, cfg=cfg)
        logger.warning(
            "Transação bloqueada por blacklist",
            extra={"transaction_id": tx_id, "status": result.status, "risk_score": 100},
        )
        return result

    # RTT 2: Pipeline atômico para Sliding Window Log + Device Card Ring
    now_ts = time.time()
    cutoff_ts = now_ts - cfg.FRAUD_FREQUENCY_WINDOW_SECONDS
    window_key = f"tx_window:{card_hash}"
    device_key = f"device:cards:{transaction.device.device_id}"
    member_id = f"{tx_id}:{now_ts:.6f}"

    try:
        pipe = redis_client.pipeline(transaction=True)
        pipe.zremrangebyscore(window_key, "-inf", cutoff_ts)
        pipe.zadd(window_key, {member_id: now_ts})
        pipe.zcard(window_key)
        pipe.expire(window_key, cfg.FRAUD_FREQUENCY_WINDOW_SECONDS)
        pipe.sadd(device_key, card_hash)
        pipe.scard(device_key)
        pipe.expire(device_key, cfg.FRAUD_DEVICE_WINDOW_SECONDS)
        pipe_res = pipe.execute()
        tx_count_in_window = int(pipe_res[2])
        distinct_cards_on_device = int(pipe_res[5])
    except RedisError as exc:
        logger.error("Redis indisponível no pipeline de velocidade (tx_id=%s): %s", tx_id, exc)
        return _build_redis_degraded_result(cfg)

    last_tx = _safe_json_loads(raw_last_tx, "last_tx")
    card_stats = _safe_json_loads(raw_stats, "card_stats")

    ctx = EvaluationContext(
        transaction=transaction,
        blacklisted=False,
        last_tx=last_tx,
        card_stats=card_stats,
        tx_count_in_window=tx_count_in_window,
        distinct_cards_on_device=distinct_cards_on_device,
    )
    result = evaluate_rules(ctx, rules=rules, cfg=cfg)

    # RTT 3 (somente aprovadas): atualiza referência geográfica e estatísticas do cartão
    if result.status == "APPROVED":
        loc = transaction.device.location
        current_geo = {
            "latitude": loc.latitude,
            "longitude": loc.longitude,
            "timestamp": parse_timestamp(transaction.timestamp).isoformat(),
        }
        _update_approved_state(
            redis_client=redis_client,
            card_hash=card_hash,
            last_tx=last_tx,
            card_stats=card_stats,
            current_geo=current_geo,
            amount=float(transaction.amount),
            cfg=cfg,
        )
        logger.info(
            "Transação aprovada",
            extra={
                "transaction_id": tx_id,
                "status": result.status,
                "risk_score": result.risk_score,
                "amount": str(transaction.amount),
            },
        )
    else:
        logger.warning(
            "Transação sinalizada pelo motor antifraude",
            extra={
                "transaction_id": tx_id,
                "status": result.status,
                "risk_score": result.risk_score,
                "rules": [hit.code for hit in result.hits],
            },
        )

    return result
