"""Simulador interativo de tráfego e ataques para demonstração ao vivo do motor antifraude.

Executa cenários realistas contra a API local e reporta decisões, score de risco,
auditoria persistida no PostgreSQL e percentis de latência (p50, p95, p99).
"""

import argparse
import statistics
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx


def _make_payload(
    *,
    user_id: str,
    card_number: str,
    amount: float = 120.50,
    mcc: int = 5411,
    device_id: str = "dev_sim_android_01",
    latitude: float = -23.5505,
    longitude: float = -46.6333,
    city: str = "Sao Paulo",
    country: str = "BR",
    timestamp: datetime | None = None,
) -> dict:
    ts = (timestamp or datetime.now(UTC)).isoformat()
    return {
        "transaction_id": str(uuid.uuid4()),
        "user_id": user_id,
        "amount": amount,
        "currency": "BRL",
        "timestamp": ts,
        "merchant": {"id": f"merch_{mcc}", "category_code": mcc},
        "device": {
            "ip_address": "177.138.45.12",
            "device_id": device_id,
            "location": {
                "latitude": latitude,
                "longitude": longitude,
                "city": city,
                "country": country,
            },
        },
        "payment": {"method": "credit_card", "card_number": card_number},
    }


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def run_simulation(base_url: str) -> None:
    latencies_ms: list[float] = []
    user_id = str(uuid.uuid4())
    run_suffix = str(uuid.uuid4().int)[-6:]
    card_main = f"4111 2222 33{run_suffix[:2]} {run_suffix[2:]}"
    card_ring_a = f"5222 1111 00{run_suffix[:2]} {run_suffix[2:]}"
    card_ring_b = f"5333 1111 00{run_suffix[:2]} {run_suffix[2:]}"
    card_ring_c = f"5444 1111 00{run_suffix[:2]} {run_suffix[2:]}"
    card_blocked = f"4999 8888 77{run_suffix[:2]} {run_suffix[2:]}"
    ring_device = f"dev_fraud_ring_{run_suffix}"

    with httpx.Client(base_url=base_url, timeout=10.0) as client:
        print(f"=== Simulador Antifraude ({base_url}) ===\n")
        health = client.get("/health")
        print(f"[Health] HTTP {health.status_code} -> {health.json()}\n")

        def send(label: str, payload: dict, headers: dict | None = None) -> dict:
            t0 = time.perf_counter()
            resp = client.post("/v1/transaction", json=payload, headers=headers or {})
            elapsed = (time.perf_counter() - t0) * 1000
            latencies_ms.append(elapsed)
            data = resp.json()
            status_val = data.get("status")
            score_val = data.get("risk_score", "-")
            replay_val = data.get("idempotent_replay", False)
            print(
                f"  • {label:<34} | {status_val:<8} | score={score_val:>3} "
                f"| {elapsed:6.1f}ms | replay={replay_val}"
            )
            if data.get("reasons"):
                print(f"      Motivos: {'; '.join(data['reasons'])}")
            return data

        # 1. Compra normal + replay idempotente
        print("1) Compra normal + teste de Idempotency-Key:")
        base_ts = datetime.now(UTC)
        idem_key = f"sim-idem-{uuid.uuid4()}"
        tx_ok = _make_payload(
            user_id=user_id,
            card_number=card_main,
            amount=185.90,
            timestamp=base_ts,
        )
        first_res = send("Compra legítima (SP)", tx_ok, headers={"Idempotency-Key": idem_key})
        send("Retry com mesmo Idempotency-Key", tx_ok, headers={"Idempotency-Key": idem_key})

        # 2. Revisão manual (valor elevado / MCC de alto risco)
        print("\n2) Cenários de Revisão Manual (REVIEW):")
        send(
            "Valor alto (R$ 6.500,00)",
            _make_payload(
                user_id=user_id,
                card_number=f"4555 0000 11{run_suffix[:2]} {run_suffix[2:]}",
                amount=6500.00,
                device_id=f"dev_high_val_{run_suffix}",
            ),
        )
        send(
            "MCC de alto risco (Cripto 6051)",
            _make_payload(
                user_id=user_id,
                card_number=f"4666 0000 11{run_suffix[:2]} {run_suffix[2:]}",
                amount=900.00,
                mcc=6051,
                device_id=f"dev_mcc_{run_suffix}",
            ),
        )

        # 3. Viagem impossível (São Paulo -> Tóquio em 5 minutos)
        print("\n3) Ataque de Viagem Impossível (São Paulo -> Tóquio em 5 min):")
        send(
            "Uso em Tóquio 5min após SP",
            _make_payload(
                user_id=user_id,
                card_number=card_main,
                amount=220.00,
                latitude=35.6762,
                longitude=139.6503,
                city="Tokyo",
                country="JP",
                timestamp=base_ts + timedelta(minutes=5),
            ),
        )

        # 4. Card Testing (rajada de 4 tentativas em segundos na janela deslizante)
        print("\n4) Ataque de Card Testing (rajada > 3 txs / 60s):")
        card_burst = f"4777 3333 22{run_suffix[:2]} {run_suffix[2:]}"
        for idx in range(1, 5):
            send(
                f"Tentativa de burst #{idx}",
                _make_payload(
                    user_id=user_id,
                    card_number=card_burst,
                    amount=5.00 + idx,
                    device_id=f"dev_burst_{run_suffix}",
                ),
            )

        # 5. Fraud Ring (múltiplos cartões no mesmo device_id)
        print("\n5) Fraud Ring (3 cartões distintos no mesmo device_id):")
        for idx, card in enumerate([card_ring_a, card_ring_b, card_ring_c], start=1):
            send(
                f"Device compartilhado (cartão #{idx})",
                _make_payload(
                    user_id=user_id,
                    card_number=card,
                    amount=120.00,
                    device_id=ring_device,
                ),
            )

        # 6. Blacklist via API (fail-fast sem SQS)
        print("\n6) Gestão de Blacklist via API (POST -> tentativa -> DELETE):")
        bl_create = client.post(
            "/v1/blacklist",
            json={
                "card_number": card_blocked,
                "reason": "Cartão reportado como clonado",
                "ttl_seconds": 300,
            },
        ).json()
        card_blocked_hash = bl_create["card_hash"]
        send(
            "Tentativa com cartão na blacklist",
            _make_payload(
                user_id=user_id,
                card_number=card_blocked,
                device_id=f"dev_bl_{run_suffix}",
            ),
        )
        client.delete(f"/v1/blacklist/{card_blocked_hash}")

        # 7. Conferência da auditoria assíncrona no PostgreSQL
        print("\n7) Aguardando worker persistir lote no PostgreSQL...")
        persisted = None
        for _ in range(10):
            check = client.get(f"/v1/transactions/{first_res['transaction_id']}")
            if check.status_code == 200:
                persisted = check.json()
                break
            time.sleep(0.5)

        if persisted:
            print(
                f"  • Auditoria OK: tx={persisted['id']} status={persisted['status']} "
                f"score={persisted['risk_score']} merchant={persisted['merchant_id']}"
            )
            flagged = client.get(
                f"/v1/users/{user_id}/transactions", params={"status": "REJECTED"}
            ).json()
            print(f"  • Rejeitadas persistidas para o usuário (índice parcial): {flagged['total']}")
        else:
            print("  • Aviso: transação ainda não apareceu no PostgreSQL (verifique o worker).")

        print("\n=== Resumo de Latência HTTP ===")
        print(f"  Total de chamadas : {len(latencies_ms)}")
        print(f"  Média             : {statistics.mean(latencies_ms):.2f} ms")
        print(f"  p50               : {_percentile(latencies_ms, 50):.2f} ms")
        print(f"  p95               : {_percentile(latencies_ms, 95):.2f} ms")
        print(f"  p99               : {_percentile(latencies_ms, 99):.2f} ms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Simula cenários antifraude contra a API.")
    parser.add_argument("--url", default="http://localhost:8000", help="URL base da API")
    args = parser.parse_args()
    run_simulation(args.url)
