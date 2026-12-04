# Financial Fraud Detection Engine

[![CI](https://github.com/RafaCoelho33/financial_fraud_detection/actions/workflows/ci.yml/badge.svg)](https://github.com/RafaCoelho33/financial_fraud_detection/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Redis](https://img.shields.io/badge/Redis-7.0-DC382D?style=for-the-badge&logo=redis&logoColor=white)](https://redis.io/)
[![AWS SQS](https://img.shields.io/badge/AWS_SQS-Queue_%2B_DLQ-FF9900?style=for-the-badge&logo=amazonsqs&logoColor=white)](https://aws.amazon.com/sqs/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Alembic](https://img.shields.io/badge/Alembic-SQL_Migrations-6BA81E?style=for-the-badge)](https://alembic.sqlalchemy.org/)
[![Prometheus](https://img.shields.io/badge/Prometheus-Metrics-E6522C?style=for-the-badge&logo=prometheus&logoColor=white)](https://prometheus.io/)
[![Terraform](https://img.shields.io/badge/Terraform-1.5+-844FBA?style=for-the-badge&logo=terraform&logoColor=white)](https://www.terraform.io/)

> **Motor de Detecção de Fraudes Financeiras em Tempo Real** construído com **Arquitetura Orientada a Eventos (Write-Behind)**, **Risk Score dinâmico (0–100)** em Redis, persistência em lote no PostgreSQL e observabilidade pronta para produção.

---

## 1. O Problema que Este Projeto Resolve

Em pagamentos com cartão, o antifraude precisa equilibrar quatro exigências ao mesmo tempo:

1. **Resposta rápida (< 50 ms):** O caixa ou e-commerce não pode ficar esperando gravação em banco relacional.
2. **Resistência a picos:** Datas promocionais geram rajadas de requisições que derrubariam escritas diretas no PostgreSQL.
3. **Decisões com nuance (não apenas "sim" ou "não"):** Nem toda suspeita deve ser bloqueada imediatamente — algumas precisam ir para **revisão manual (`REVIEW`)**.
4. **Privacidade e rastreabilidade:** Números de cartão (PAN) nunca trafegam nem são gravados em texto plano, e toda decisão precisa deixar trilha completa de auditoria.

---

## 2. Como a Arquitetura Funciona (Fluxo End-to-End)

```text
  [ Cliente / Gateway ]
         │  POST /v1/transaction  (Headers: Idempotency-Key, X-Correlation-ID)
         ▼
  [ FastAPI + Middleware de Observabilidade ]
         │  1. Propaga X-Correlation-ID e mede latência no Prometheus
         │  2. Verifica Idempotency-Key no Redis (evita reavaliar retries de rede)
         │  3. Valida contrato (Pydantic V2: Decimal, lat/lon, ISO-4217)
         │  4. Mascara PAN (****1234) e gera HMAC-SHA256 com pepper secreto
         ▼
  [ Motor de Risco em Tempo Real (Redis 7 — 1 a 3 RTTs) ]
         │  • RTT 1 (MGET): lê blacklist + última localização + média histórica de uma vez
         │      └─ Se estiver na Blacklist -> HTTP 200 REJECTED imediato (fail-fast, sem SQS)
         │  • RTT 2 (MULTI/EXEC): atualiza Sliding Window real (Sorted Set) + cartões por device
         │  • Em memória (0 RTT): Haversine (viagem impossível), anomalia de valor e MCC de risco
         │  • RTT 3 (se APPROVED): atualiza última localização (sem sobrescrever eventos mais novos)
         │                         e média móvel do cartão
         │
         ├───────────────────────────────┐
         │ Resposta síncrona (HTTP 200)  │ Publica evento + X-Correlation-ID
         │ APPROVED / REVIEW / REJECTED  ▼
         ▼                      [ AWS SQS + DLQ ]
  [ Terminal / App ]                     │ Long Polling (lotes de até 10 mensagens)
                                         ├──► Poison pill (JSON/schema inválido) -> DLQ rápida
                                         ▼
                                [ Worker em Lote ]
                                         │ 1 única transação ACID (execute_values)
                                         ▼
                                [ PostgreSQL 15 ]
                                  • Tabela única 'transactions' com auditoria completa
                                  • Índice parcial dedicado para REVIEW / REJECTED
```

> As decisões arquiteturais detalhadas estão documentadas nos ADRs em [docs/adr/](docs/adr/).

---

## 3. Motor de Risco Dinâmico (Risk Score 0–100)

Cada regra é uma função pura e independente em [app/services/rules.py](app/services/rules.py). Quando uma regra dispara, ela adiciona pontos ao **Risk Score** (limitado a 100):

| Código da Regra | O que detecta | Como funciona | Peso |
| :--- | :--- | :--- | :---: |
| `CARD_BLACKLISTED` | Cartão em lista de bloqueio | Chave `blacklist:card:{hash}` no Redis (*fail-fast*, não vai ao SQS) | **100** |
| `IMPOSSIBLE_TRAVEL` | Cartão usado em locais distantes em tempo impossível | Fórmula de Haversine: > 1.000 km/h ou > 1 km em < 10s | **85** |
| `HIGH_FREQUENCY` | *Card Testing* (bots testando rajadas) | **Janela deslizante real** (`Sorted Set`) > 3 transações / 60s | **80** |
| `DEVICE_CARD_RING` | Múltiplos cartões no mesmo aparelho (*fraud ring*) | `SET` no Redis contando > 2 cartões distintos no mesmo `device_id` | **50** |
| `HIGH_AMOUNT` / `AMOUNT_ANOMALY` | Valor fora do padrão | Compra >= R$ 5.000 ou >= 4x a média histórica do cartão | **45** |
| `HIGH_RISK_MCC` | Categoria sensível com valor relevante | MCC de alto risco (ex.: `6051` cripto, `7995` apostas) com valor >= R$ 500 | **40** |

### Faixas de Decisão (configuráveis via variáveis de ambiente)
* **`0 – 39` → `APPROVED`:** Compra liberada e usada para atualizar histórico geográfico e média de valor.
* **`40 – 79` → `REVIEW`:** Compra suspeita encaminhada para revisão manual / autenticação extra.
* **`80 – 100` → `REJECTED`:** Bloqueada automaticamente por alto risco de fraude.

### E se o Redis ficar indisponível?
O comportamento é explícito pela variável `FRAUD_FAIL_OPEN`:
* `FRAUD_FAIL_OPEN=false` (**padrão**): a transação não é aprovada no escuro — ela degrada com segurança para **`REVIEW`** (motivo `REDIS_UNAVAILABLE`) e é registrada no SQS/PostgreSQL.
* `FRAUD_FAIL_OPEN=true`: prioriza conversão aprovando temporariamente e incrementa a métrica `fraud_redis_errors_total`.

---

## 4. Banco de Dados, Índice Parcial e Alembic

### Por que uma única tabela `transactions` com Índice Parcial?
Em vez de manter duas tabelas quase idênticas (`transactions` e `rejected_transactions`), todas as transações auditadas ficam na tabela única `transactions` com `status`, `risk_score`, `reasons JSONB` e `metadata JSONB`:
* Facilita transições de estado (ex.: uma transação `REVIEW` aprovada depois por um analista).
* Mantém o extrato completo por usuário em uma única consulta sem `UNION`.
* Para acelerar o histórico de transações suspeitas/rejeitadas por usuário, usamos um **índice parcial** do PostgreSQL:
  ```sql
  CREATE INDEX idx_transactions_flagged_by_user
      ON transactions (user_id, timestamp DESC)
      WHERE status IN ('REVIEW', 'REJECTED');
  ```
  Ele ocupa muito menos espaço que um índice completo e entrega a mesma velocidade de uma tabela separada quando filtramos `status=REJECTED` ou `status=REVIEW`.

### Como o Alembic entra no projeto (sem abrir mão de Psycopg2 puro)
O script [01-schema.sql](docker/initdb/01-schema.sql) só roda quando o volume do PostgreSQL é criado do zero. Em um banco que já tem dados, alterações de schema precisam ser aplicadas de forma controlada e rastreável.

Para isso usamos o **Alembic em modo SQL puro**:
* **Em tempo de execução (API e Worker):** continuamos usando **100% Psycopg2 nativo** (SQL parametrizado, CTE atômica e `execute_values` em lote) — sem ORM e sem overhead de memória.
* **Na evolução do schema:** as migrações em [alembic/versions/](alembic/versions/) executam SQL puro via `op.execute(...)`, versionando o histórico (`001_initial_schema` → `002_risk_audit_partial_idx`) com suporte a `upgrade` e `downgrade`.

Comandos úteis:
```bash
# Aplicar todas as migrações pendentes dentro do container
docker compose -f docker-compose.dev.yml exec api alembic upgrade head

# Conferir revisão atual aplicada no banco
docker compose -f docker-compose.dev.yml exec api alembic current

# Reverter a última migração (ex.: voltar da 002 para a 001)
docker compose -f docker-compose.dev.yml exec api alembic downgrade -1
```

---

## 5. Endpoints da API

A documentação interativa (OpenAPI / Swagger) fica disponível em `http://localhost:8000/docs`.

| Método | Rota | O que faz |
| :--- | :--- | :--- |
| `POST` | `/v1/transaction` | Avalia a transação, retorna HTTP `200` com `status` (`APPROVED`/`REVIEW`/`REJECTED`), `risk_score` e `triggered_rules`. Aceita `Idempotency-Key` e `X-Correlation-ID`. |
| `GET` | `/v1/transactions/{id}` | Consulta uma transação persistida no PostgreSQL com trilha completa de auditoria. |
| `GET` | `/v1/users/{user_id}/transactions` | Lista histórico paginado do usuário (`?status=REJECTED&limit=50&offset=0`). |
| `POST` | `/v1/blacklist` | Adiciona cartão (por `card_number` convertido em HMAC ou `card_hash`) à blacklist no Redis, com TTL opcional. |
| `GET` | `/v1/blacklist/{card_hash}` | Verifica se o cartão está bloqueado, motivo e TTL restante. |
| `DELETE` | `/v1/blacklist/{card_hash}` | Remove o cartão da blacklist. |
| `GET` | `/health` | Checa **Redis**, **SQS** e **PostgreSQL** (`200 healthy`, `200 degraded` se apenas o banco cair, `503 unhealthy` se Redis ou SQS caírem). |
| `GET` | `/metrics` | Expõe métricas no formato **Prometheus** (`fraud_transactions_total`, `fraud_rules_triggered_total`, `fraud_evaluation_duration_seconds`, `worker_messages_processed_total`, etc.). |

---

## 6. Como Executar em 1 Comando

### Pré-requisitos
* [Docker](https://www.docker.com/) com Docker Compose
* [Python 3.11+](https://www.python.org/) (para rodar testes/simulador localmente)

### Subir todo o ecossistema
```bash
cp .env.example .env.dev
docker compose -f docker-compose.dev.yml up -d --build
```
*(Ou simplesmente `make up`.)*

Ao subir:
1. O **PostgreSQL** inicializa o schema e o usuário seed automaticamente.
2. O **LocalStack** executa [init-sqs.sh](docker/localstack/init-sqs.sh) criando a fila principal e a DLQ com `RedrivePolicy` (espelhando o [terraform/main.tf](terraform/main.tf)) antes mesmo da API e do Worker iniciarem.
3. O **Terraform** continua pronto em `terraform/` caso queira aplicar IaC manualmente (`make tf-apply`) ou apontar para a AWS real.

### Rodar a demonstração completa (simulador de ataques)
```bash
python scripts/simulate_traffic.py
```
O script executa compra normal + replay idempotente (`Idempotency-Key`), revisão manual (valor alto e MCC de cripto), viagem impossível (São Paulo → Tóquio em 5 min), *Card Testing*, *Fraud Ring* no mesmo device, bloqueio/desbloqueio na Blacklist via API, confirma a persistência assíncrona no PostgreSQL e imprime `p50`/`p95`/`p99` de latência.

---

## 7. Testes, Qualidade e Benchmark de Carga

```bash
# Instalar dependências de desenvolvimento
pip install -r requirements-dev.txt

# Lint e formatação (Ruff)
ruff check app tests scripts utils alembic
ruff format --check app tests scripts utils alembic

# Testes unitários rápidos (com fakeredis e relatório de cobertura)
python -m pytest tests/unit -v --cov=app --cov-report=term-missing

# Testes de integração End-to-End (sem mocks — exige Docker Compose rodando)
python -m pytest tests/integration -v -m integration

# Benchmark de carga com k6 (valida SLA p95 < 50ms)
k6 run loadtest/k6_transactions.js
```

---

## 8. Observabilidade e Rastreabilidade

* **Logs estruturados em JSON:** tanto a API quanto o Worker emitem logs em JSON contendo `timestamp`, `level`, `logger`, `correlation_id`, `transaction_id`, `status` e `risk_score`.
* **Correlation ID ponta a ponta:** o header `X-Correlation-ID` recebido (ou gerado) na API é devolvido ao cliente, anexado em `MessageAttributes` do SQS e restaurado no contexto de log do Worker ao gravar o lote no PostgreSQL.
* **Métricas Prometheus (`/metrics`):** prontas para raspagem por Prometheus/Grafana sem precisar de bibliotecas pesadas.

---

## 9. Estrutura do Repositório

```text
financial_fraud_detection/
├── .github/workflows/ci.yml       # Pipeline CI (Ruff, Pytest + Coverage, Terraform, Docker)
├── alembic/                       # Migrações versionadas em SQL puro (sem ORM em runtime)
│   ├── env.py
│   └── versions/
│       ├── 001_initial_schema.py
│       └── 002_add_risk_audit_and_partial_index.py
├── app/
│   ├── core/
│   │   ├── aws.py                 # Cliente SQS boto3 em cache com timeouts
│   │   ├── config.py              # Settings tipadas (limiares dinâmicos, pepper, fail policy)
│   │   ├── observability.py       # Logs JSON, Correlation ID e métricas Prometheus
│   │   └── redis.py               # Pool Redis com timeouts curtos e healthcheck
│   ├── db/
│   │   ├── connection.py          # ThreadedConnectionPool (Psycopg2)
│   │   └── dao/
│   │       ├── base.py            # BaseDAO com execução SQL parametrizada
│   │       └── transaction_dao.py # CTE atômica, batch execute_values e consultas de auditoria
│   ├── routers/
│   │   ├── blacklist.py           # Gestão da Blacklist (/v1/blacklist)
│   │   ├── health.py              # Healthcheck real Redis + SQS + PostgreSQL
│   │   └── transactions.py        # Ingestão idempotente + consulta de auditoria
│   ├── schemas/
│   │   └── transaction.py         # Pydantic V2: HMAC-SHA256, Decimal, bounds geográficos
│   ├── services/
│   │   ├── blacklist.py           # Operações de Blacklist no Redis
│   │   ├── fraud_detector.py      # Orquestrador Redis (MGET + Sliding Window + state update)
│   │   ├── geo.py                 # Haversine e detecção de viagem impossível (puro)
│   │   ├── idempotency.py         # Cache de respostas por Idempotency-Key
│   │   ├── rules.py               # Pipeline declarativo de 6 regras + Risk Score (0-100)
│   │   └── sqs.py                 # Publicação SQS com correlation_id e healthcheck
│   ├── worker/
│   │   └── consumer.py            # Consumo em lote, poison-pill fast-DLQ e graceful shutdown
│   └── main.py                    # Entrypoint FastAPI + middleware + /metrics
├── docker/
│   ├── Dockerfile                 # Imagem compartilhada (API, Worker e CLI Alembic)
│   ├── initdb/                    # DDL inicial + seed de desenvolvimento
│   └── localstack/init-sqs.sh     # Provisionamento automático de fila + DLQ no LocalStack
├── docs/adr/                      # Architecture Decision Records (ADRs 001 a 003)
├── loadtest/k6_transactions.js    # Teste de carga reproduzível (SLA p95 < 50ms)
├── scripts/simulate_traffic.py    # Simulador CLI de cenários normais e ataques
├── terraform/main.tf              # IaC declarativa das filas SQS e DLQ
├── tests/
│   ├── unit/                      # Testes unitários rápidos (regras, API, worker)
│   └── integration/               # Testes E2E reais contra Postgres + Redis + LocalStack
├── utils/peek_queue.py            # Utilitário CLI para inspecionar fila principal ou --dlq
├── Makefile                       # Atalhos de 1 comando (up, test, migrate, simulate, lint)
├── docker-compose.dev.yml         # Ecossistema local com healthchecks e YAML anchors
└── pyproject.toml                 # Configuração Ruff e Pytest
```

---

## 10. Autor & Contato

* **GitHub**: [@RafaCoelho33](https://github.com/RafaCoelho33)
* **LinkedIn**: [Rafael Coelho](https://www.linkedin.com/in/rafael-coelho-15383a241)
