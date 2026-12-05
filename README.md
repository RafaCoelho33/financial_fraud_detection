# Financial Fraud Detection Engine

[![CI](https://github.com/RafaCoelho33/financial_fraud_detection/actions/workflows/ci.yml/badge.svg)](https://github.com/RafaCoelho33/financial_fraud_detection/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Redis](https://img.shields.io/badge/Redis-7.0-DC382D?style=for-the-badge&logo=redis&logoColor=white)](https://redis.io/)
[![AWS SQS](https://img.shields.io/badge/AWS_SQS-LocalStack_%2B_DLQ-FF9900?style=for-the-badge&logo=amazonsqs&logoColor=white)](https://aws.amazon.com/sqs/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Terraform](https://img.shields.io/badge/Terraform-1.5+-844FBA?style=for-the-badge&logo=terraform&logoColor=white)](https://www.terraform.io/)

> **Motor de Detecção de Fraudes Financeiras em Tempo Real** com **Arquitetura Orientada a Eventos (Write-Behind)**, **Risk Score dinâmico (0–100)** em Redis, idempotência via `transaction_id`, buffer assíncrono em SQS (LocalStack + Terraform) e persistência em lote no PostgreSQL.

---

## 1. Arquitetura e Fluxo End-to-End

![Arquitetura do Financial Fraud Detection Engine](docs/architecture.svg)

> Versão editorial completa (HTML): [docs/architecture.html](docs/architecture.html).

---

## 2. Motor de Risco Dinâmico (Risk Score 0–100)

Cada regra é uma função pura em [app/services/rules.py](app/services/rules.py). O score final é a soma dos pesos (limitado a 100):

| Código | O que detecta | Regra | Peso |
| :--- | :--- | :--- | :---: |
| `CARD_BLACKLISTED` | Cartão em lista de bloqueio | Chave `blacklist:card:{hash}` no Redis (*fail-fast*) | **100** |
| `IMPOSSIBLE_TRAVEL` | Viagem impossível | Haversine > 1.000 km/h ou > 1 km em < 10s | **85** |
| `HIGH_FREQUENCY` | *Card Testing* (rajadas) | Sliding Window (`Sorted Set`) > 3 transações / 60s | **80** |
| `DEVICE_CARD_RING` | Múltiplos cartões no mesmo device | `SET` no Redis > 2 cartões distintos no `device_id` | **50** |
| `HIGH_AMOUNT` / `AMOUNT_ANOMALY` | Valor fora do padrão | Valor >= R$ 5.000 ou >= 4x a média histórica | **45** |
| `HIGH_RISK_MCC` | Categoria sensível | MCC de risco (`6051`, `7995`, `4829`, `6012`) >= R$ 500 | **40** |

**Faixas de decisão:** `0–39` → `APPROVED` | `40–79` → `REVIEW` | `80–100` → `REJECTED`.

---

## 3. Endpoints da API

Documentação interativa (Swagger): `http://localhost:8000/docs`.  
Todos os endpoints recebem e retornam JSON (`dict` / `list[dict]`) diretamente em [app/main.py](app/main.py).

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `POST` | `/v1/transaction` | Avalia risco, aplica idempotência por `transaction_id` e enfileira no SQS. |
| `GET` | `/v1/transactions/{transaction_id}` | Consulta uma transação persistida no PostgreSQL. |
| `GET` | `/v1/users/{user_id}/transactions` | Lista o histórico de transações do usuário. |
| `POST` | `/v1/blacklist` | Adiciona cartão (por `card_number` ou `card_hash`) à blacklist no Redis. |
| `GET` | `/v1/blacklist/{card_hash}` | Consulta status e TTL do cartão na blacklist. |
| `DELETE` | `/v1/blacklist/{card_hash}` | Remove o cartão da blacklist. |
| `GET` | `/health` | Verificação simples de disponibilidade (`{"status": "ok"}`). |

---

## 4. Como Executar (Ponto Único)

### Pré-requisitos
* [Docker](https://www.docker.com/) + Docker Compose
* [Terraform](https://www.terraform.io/) / `tflocal`
* [Python 3.11+](https://www.python.org/)

### Subir todo o ambiente
```bash
cp .env.example .env.dev
make up
```
O comando `make up` sobe os containers (`postgres`, `redis`, `localstack`, `api`, `worker`) e provisiona automaticamente as filas SQS + DLQ via [terraform/main.tf](terraform/main.tf). O schema do PostgreSQL é inicializado via [docker/initdb/01-schema.sql](docker/initdb/01-schema.sql).

### Outros comandos úteis (`Makefile`)
```bash
make reset            # Derruba volumes e recria todo o ambiente (Docker + Terraform)
make logs             # Acompanha logs da API e do Worker
make simulate         # Executa o simulador de tráfego e ataques
make peek             # Inspeciona mensagens na fila principal SQS
make peek-dlq         # Inspeciona mensagens na Dead Letter Queue
```

---

## 5. Testes e Qualidade

```bash
pip install -r requirements.txt

# Lint e formatação (Ruff)
make lint

# Testes unitários (com fakeredis e cobertura)
make test

# Testes de integração E2E (requer make up rodando)
make test-integration
```

---

## 6. Estrutura do Repositório

```text
financial_fraud_detection/
├── .github/workflows/ci.yml       # CI (Ruff, Pytest + Coverage, Terraform, Docker)
├── app/
│   ├── core/
│   │   ├── aws.py                 # Cliente SQS boto3
│   │   ├── config.py              # Settings tipadas (defaults locais)
│   │   ├── observability.py       # Logs JSON + middleware X-Correlation-ID
│   │   └── redis.py               # Pool de conexões Redis
│   ├── db/
│   │   ├── connection.py          # ThreadedConnectionPool (Psycopg2)
│   │   └── dao/transaction_dao.py # CTE atômica, batch execute_values e consultas
│   ├── schemas/transaction.py     # Modelos Pydantic V2 (validação e HMAC-SHA256)
│   ├── services/
│   │   ├── blacklist.py           # BlacklistService (@staticmethod)
│   │   ├── fraud_detector.py      # Orquestrador do motor de risco no Redis
│   │   ├── geo.py                 # Haversine e viagem impossível
│   │   ├── idempotency.py         # IdempotencyService por transaction_id
│   │   ├── rules.py               # 6 regras puras + Risk Score (0-100)
│   │   └── sqs.py                 # Publicação SQS com correlation_id
│   ├── worker/consumer.py         # Worker em lote (SQS -> PostgreSQL)
│   └── main.py                    # Entrypoint FastAPI com todas as rotas
├── docker/
│   ├── Dockerfile
│   └── initdb/                    # Schema SQL inicial + seed
├── docs/architecture.html         # Diagrama editorial SVG da arquitetura
├── scripts/simulate_traffic.py    # Simulador CLI de cenários e ataques
├── terraform/main.tf              # IaC das filas SQS e DLQ (LocalStack)
├── tests/
│   ├── unit/                      # Testes unitários (API, regras, worker)
│   └── integration/               # Testes E2E contra Docker
├── utils/peek_queue.py            # Utilitário CLI para inspecionar SQS/DLQ
├── Makefile                       # Ponto único de execução (up, reset, test, lint)
├── docker-compose.dev.yml
├── pyproject.toml                 # Configuração Ruff e Pytest
└── requirements.txt               # Dependências unificadas
```
