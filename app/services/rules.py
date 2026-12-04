from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings, settings
from app.schemas.transaction import DecisionStatus, TransactionSchema
from app.services.geo import check_impossible_travel


@dataclass(frozen=True)
class RuleHit:
    code: str
    reason: str
    weight: int
    short_circuit: bool = False


@dataclass(frozen=True)
class EvaluationContext:
    transaction: TransactionSchema
    blacklisted: bool = False
    blacklist_reason: str | None = None
    last_tx: dict[str, Any] | None = None
    card_stats: dict[str, Any] | None = None
    tx_count_in_window: int = 0
    distinct_cards_on_device: int = 0


@dataclass(frozen=True)
class EvaluationResult:
    status: DecisionStatus
    is_valid: bool
    risk_score: int
    blacklisted: bool
    hits: list[RuleHit] = field(default_factory=list)
    redis_degraded: bool = False

    @property
    def reasons(self) -> list[str]:
        return [hit.reason for hit in self.hits]


RuleFn = Callable[[EvaluationContext, Settings], RuleHit | None]


def blacklist_rule(ctx: EvaluationContext, _cfg: Settings) -> RuleHit | None:
    if not ctx.blacklisted:
        return None
    card_label = ctx.transaction.payment.card_number or "N/A"
    suffix = f" ({ctx.blacklist_reason})" if ctx.blacklist_reason else ""
    return RuleHit(
        code="CARD_BLACKLISTED",
        reason=f"Cartão {card_label} bloqueado em blacklist preventiva{suffix}.",
        weight=100,
        short_circuit=True,
    )


def frequency_sliding_window_rule(ctx: EvaluationContext, cfg: Settings) -> RuleHit | None:
    if ctx.tx_count_in_window <= cfg.FRAUD_MAX_TX_PER_MINUTE:
        return None
    return RuleHit(
        code="HIGH_FREQUENCY",
        reason=(
            f"Alta frequência de transações ({ctx.tx_count_in_window} transações "
            f"na janela deslizante de {cfg.FRAUD_FREQUENCY_WINDOW_SECONDS}s)."
        ),
        weight=80,
    )


def impossible_travel_rule(ctx: EvaluationContext, cfg: Settings) -> RuleHit | None:
    if not ctx.last_tx:
        return None

    loc = ctx.transaction.device.location
    current_geo = {
        "latitude": loc.latitude,
        "longitude": loc.longitude,
        "timestamp": ctx.transaction.timestamp,
    }
    result = check_impossible_travel(
        last_tx=ctx.last_tx,
        current_tx=current_geo,
        max_kmh=cfg.FRAUD_MAX_TRAVEL_SPEED_KMH,
        simultaneous_window_seconds=cfg.FRAUD_SIMULTANEOUS_WINDOW_SECONDS,
        simultaneous_max_distance_km=cfg.FRAUD_SIMULTANEOUS_MAX_DISTANCE_KM,
    )
    if not result.is_impossible:
        return None

    if result.is_simultaneous:
        msg = (
            f"Viagem impossível detectada ({result.distance_km} km em menos de "
            f"{int(cfg.FRAUD_SIMULTANEOUS_WINDOW_SECONDS)} segundos - locais simultâneos)."
        )
    else:
        msg = f"Viagem impossível detectada ({result.distance_km} km a {result.speed_kmh} km/h)."

    return RuleHit(code="IMPOSSIBLE_TRAVEL", reason=msg, weight=85)


def device_ring_rule(ctx: EvaluationContext, cfg: Settings) -> RuleHit | None:
    if ctx.distinct_cards_on_device <= cfg.FRAUD_MAX_CARDS_PER_DEVICE:
        return None
    return RuleHit(
        code="DEVICE_CARD_RING",
        reason=(
            f"Dispositivo '{ctx.transaction.device.device_id}' utilizado por "
            f"{ctx.distinct_cards_on_device} cartões distintos na janela recente."
        ),
        weight=50,
    )


def amount_anomaly_rule(ctx: EvaluationContext, cfg: Settings) -> RuleHit | None:
    amount = float(ctx.transaction.amount)

    if ctx.card_stats:
        tx_count = int(ctx.card_stats.get("count", 0))
        avg_amount = float(ctx.card_stats.get("avg_amount", 0.0))
        if tx_count >= 3 and avg_amount > 0:
            ratio = amount / avg_amount
            if ratio >= cfg.FRAUD_AMOUNT_MULTIPLIER_THRESHOLD:
                return RuleHit(
                    code="AMOUNT_ANOMALY",
                    reason=(
                        f"Valor atípico ({amount:.2f} {ctx.transaction.currency}, "
                        f"{ratio:.1f}x acima da média histórica de {avg_amount:.2f})."
                    ),
                    weight=45,
                )

    if amount >= cfg.FRAUD_HIGH_AMOUNT_THRESHOLD:
        return RuleHit(
            code="HIGH_AMOUNT",
            reason=(
                f"Valor elevado ({amount:.2f} {ctx.transaction.currency}, "
                f"acima do limiar de {cfg.FRAUD_HIGH_AMOUNT_THRESHOLD:.2f})."
            ),
            weight=45,
        )

    return None


def high_risk_mcc_rule(ctx: EvaluationContext, cfg: Settings) -> RuleHit | None:
    mcc = ctx.transaction.merchant.category_code
    amount = float(ctx.transaction.amount)
    if mcc in cfg.high_risk_mccs_set and amount >= cfg.FRAUD_HIGH_RISK_MCC_MIN_AMOUNT:
        return RuleHit(
            code="HIGH_RISK_MCC",
            reason=(
                f"Estabelecimento em MCC de alto risco ({mcc}) com valor "
                f"{amount:.2f} {ctx.transaction.currency}."
            ),
            weight=40,
        )
    return None


DEFAULT_RULES: tuple[RuleFn, ...] = (
    blacklist_rule,
    frequency_sliding_window_rule,
    impossible_travel_rule,
    device_ring_rule,
    amount_anomaly_rule,
    high_risk_mcc_rule,
)


def classify_score(score: int, cfg: Settings) -> DecisionStatus:
    if score >= cfg.FRAUD_REJECT_THRESHOLD:
        return "REJECTED"
    if score >= cfg.FRAUD_REVIEW_THRESHOLD:
        return "REVIEW"
    return "APPROVED"


def evaluate_rules(
    ctx: EvaluationContext,
    rules: Sequence[RuleFn] = DEFAULT_RULES,
    cfg: Settings = settings,
) -> EvaluationResult:
    """Executa o pipeline declarativo de regras puras e calcula o Risk Score (0-100)."""
    hits: list[RuleHit] = []
    for rule in rules:
        hit = rule(ctx, cfg)
        if hit is None:
            continue
        hits.append(hit)
        if hit.short_circuit:
            return EvaluationResult(
                status="REJECTED",
                is_valid=False,
                risk_score=100,
                blacklisted=(hit.code == "CARD_BLACKLISTED"),
                hits=hits,
            )

    risk_score = min(100, sum(hit.weight for hit in hits))
    status = classify_score(risk_score, cfg)
    return EvaluationResult(
        status=status,
        is_valid=(status == "APPROVED"),
        risk_score=risk_score,
        blacklisted=False,
        hits=hits,
    )
