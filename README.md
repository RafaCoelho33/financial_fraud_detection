# Financial Fraud Detection Engine

[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![AWS SQS](https://img.shields.io/badge/AWS_SQS-Queue-FF9900?style=for-the-badge&logo=amazonsqs&logoColor=white)](https://aws.amazon.com/sqs/)
[![Redis](https://img.shields.io/badge/Redis-7.0-DC382D?style=for-the-badge&logo=redis&logoColor=white)](https://redis.io/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Terraform](https://img.shields.io/badge/Terraform-1.5+-844FBA?style=for-the-badge&logo=terraform&logoColor=white)](https://www.terraform.io/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)

> **Microsserviço de Ingestão e Motor de Detecção de Fraudes em Tempo Real** estruturado sob **Arquitetura Orientada a Eventos (EDA)**, estratégias de **Cache Distribuído em Memória**, **Modelagem Relacional Otimizada** e **Topologia de Rede Zero Trust**.

---

## 1. Visao Geral e Desafio de Engenharia

Em sistemas de pagamentos e transações financeiras, a detecção de fraude opera sob restrições extremas:
1. **Latência Crítica (< 50ms)**: O processo de ingestão não pode reter a requisição do lojista ou da maquininha de cartão.
2. **Resiliência a Picos de Tráfego**: Promoções e datas comemorativas geram rajadas massivas de transações que podem sobrecarregar a camada de persistência.
3. **Detecção Multivetorial**: Ataques modernos utilizam padrões como *Card Testing* (testes automatizados de múltiplos cartões por bots) e clonagem geográfica (*Impossible Travel*).
4. **Segurança e Privacidade de Dados**: Números brutos de cartões (PAN) não podem trafegar desprotegidos nem ser gravados em texto plano no banco de dados.

Este projeto implementa uma solução corporativa completa para resolver esses desafios, combinando ingestão desacoplada via filas, avaliação em memória com Redis, cálculo geodésico vetorial e persistência durável no PostgreSQL.

---

## 2. Arquitetura do Sistema e Fluxo Completo

O sistema opera sob o padrão **Event-Driven Architecture (EDA)**, desacoplando a ingestão de borda da avaliação analítica em tempo real e garantindo persistência durável:

```text
┌─────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                               FLUXO COMPLETO DA APLICAÇÃO (END-TO-END)                                  │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────┘

  [ 1. CLIENTE / ORIGEM ]
       │
       │  POST /v1/transaction (JSON: PAN, valor, merchant, coordenadas, timestamp)
       ▼
  [ 2. API DE INGESTÃO (FastAPI) ]
       │  - Validação estrita de contrato via Pydantic V2
       │  - Sanitização de dados: Mascaramento do PAN (****1234) e Hashing SHA-256
       │  - Publicação síncrona da mensagem na fila
       │
       ├───────────────────────────────────────────────┐
       │ (HTTP 202 Accepted em < 50ms)                 │ (Disparo Assíncrono)
       ▼                                               ▼
  [ Terminal / E-commerce ]                 [ 3. FILA DISTRIBUÍDA (AWS SQS) ]
  (Requisição liberada com sucesso)                    │
                                                       ├─── (Falha após 3 retentativas) ───► [ AWS SQS DLQ ]
                                                       │                                     (Retenção 14 dias p/ auditoria)
                                                       │ (Long Polling / Consumo Contínuo)
                                                       ▼
                                            [ 4. WORKER DE DETECÇÃO ]
                                                       │
                                                       ▼
                                            [ 5. MOTOR ANALÍTICO (Redis 7 - Em Memória) ]
                                                       │
                                                       ├──► Regra 0: Blacklist Instantânea?
                                                       │    └─ [SIM] ──► [ ALERTA: Cartão Bloqueado ]
                                                       │
                                                       ├──► Regra 1: Card Testing (Frequência > 3/min)?
                                                       │    └─ [SIM] ──► [ ALERTA: Fraude de Alta Frequência ]
                                                       │
                                                       └──► Regra 2: Viagem Impossível (Fórmula de Haversine)?
                                                            ├─ Coordenadas da última transação no cache (TTL 24h)
                                                            ├─ Velocidade calculada > 1000 km/h ou colisão sub-10s
                                                            └─ [SIM] ──► [ ALERTA: Viagem Impossível ]
                                                       │
                                                       │ (Transação Avaliada e Aprovada / Rejeitada)
                                                       ▼
                                            [ 6. PERSISTÊNCIA DURÁVEL (PostgreSQL 15 - ACID) ]
                                               - Pool thread-safe (ThreadedConnectionPool) & Padrão DAO
                                               - Inserção na tabela 'transactions'
                                               - Atualização de histórico para auditoria e conformidade
```

---

## 3. Topologia de Rede e Seguranca Zero Trust

Para proteger os dados financeiros em nuvem, a infraestrutura adota a política de **Defesa em Profundidade**:

### Pilares de Seguranca Aplicados:
* **Banco 100% Inacessivel pela Internet**: O Amazon RDS reside exclusivamente na sub-rede privada, sem endereço IP público nem gateway direto.
* **Encadeamento de Security Groups**: O `DB-SG` autoriza a porta `5432` unicamente para o grupo de segurança `App-SG`, tornando o banco imune a scanners e ataques de força bruta externos.
* **Acesso Administrativo Via Tunel SSH**: Conexões de desenvolvimento e manutenção (via DBeaver ou scripts) são tuneladas através da instância EC2 com par de chaves assimétricas `.pem`.
* **Tráfego Interno de Produção**: Em produção, a aplicação FastAPI roda na mesma VPC e se comunica diretamente com o endpoint interno do RDS com latência de frações de milissegundo.

---

## 4. Regras e Algoritmos do Motor Antifraude

O processamento analítico no Worker avalia múltiplos vetores em frações de milissegundo:

### Regra 0: Bloqueio Imediato (Fail-Fast Blacklist)
* **Complexidade**: $\mathcal{O}(1)$ em memória via Redis.
* **Mecanismo**: Chave `blacklist:card:{card_hash}` consultada instantaneamente antes de qualquer execução de regras ou queries no banco. Se o cartão constar na lista negra, a transação é descartada imediatamente.

### Regra 1: Analise de Frequencia e Card Testing (Rate Limiting)
* **Mecanismo**: Identifica ataques automatizados por bots em que múltiplos valores baixos são testados em segundos.
* **Implementacao**: Chave `tx_count:{card_hash}` manipulada atomicamente via comando `INCR` com expiração de janela deslizante de 60 segundos (`EXPIRE 60`). Caso o contador supere 3 transações no período, a transação é flagrada como fraude de alta frequência.

### Regra 2: Viagem Impossivel (Fórmula de Haversine)
* **Conceito**: Detecta o uso do mesmo cartão físico em coordenadas geográficas distantes em um intervalo temporal incompatível com a velocidade de deslocamento humano ou aviação comercial.
* **Mecanismo Matematico**: Cálculo da distância ortodrômica (círculo máximo) sobre a superfície da Terra ($R = 6.371	ext{ km}$):

$$\Delta \phi = 	ext{rad}(	ext{lat}_2 - 	ext{lat}_1), \quad \Delta \lambda = 	ext{rad}(	ext{lon}_2 - 	ext{lon}_1)$$

$$a = \sin^2\left(rac{\Delta \phi}{2}ight) + \cos(	ext{rad}(	ext{lat}_1)) \cdot \cos(	ext{rad}(	ext{lat}_2)) \cdot \sin^2\left(rac{\Delta \lambda}{2}ight)$$

$$d = 2 \cdot R \cdot 	ext{atan2}\left(\sqrt{a}, \sqrt{1 - a}ight)$$

* **Critérios de Decisão**:
  * **Velocidade Superior a 1.000 km/h**: Flagrada como fraude de viagem impossível.
  * **Colisao Sub-10 Segundos**: Transações com distância superior a 1 km registradas em intervalo menor que 10 segundos são bloqueadas instantaneamente (locais simultâneos).
* **Estratégia de Cache de Alta Velocidade**: As coordenadas da última transação são gravadas no Redis com TTL de 24 horas (`last_tx:{card_hash}`). Se o cache expirar, o sistema realiza fallback automático para o PostgreSQL usando o índice composto.

---

## 5. Decisoes de Engenharia e Principios Arquiteturais

| Decisao | Abordagem Adotada | Racional Técnico |
| :--- | :--- | :--- |
| **Ingestao Assincrona** | AWS SQS com Long Polling | Absorve picos de carga (Black Friday) com resposta HTTP 202 imediata para o cliente, prevenindo saturação de recursos. |
| **Tolerancia a Falhas** | Dead Letter Queue (DLQ) | Mensagens com falha após 3 tentativas de processamento são movidas para a fila DLQ com retenção de 14 dias para análise e reprocessamento seguro. |
| **Camada de Banco Nativa** | Psycopg2 com DAO Pattern | Elimina overhead de memória e tempo de inicialização de ORMs pesados. Garante controle estrito de SQL parametrizado contra injeções. |
| **Gerenciamento de Conexoes**| `ThreadedConnectionPool` | Pool de conexões thread-safe reutilizável com context managers (`get_connection` e `get_cursor`), gerenciando commits e rollbacks automáticos. |
| **Estrategia Hibrida de Dados**| Redis (L1) + PostgreSQL (L2)| Redis gerencia contadores atômicos e estados de 24h a < 2ms; PostgreSQL provê persistência definitiva ACID para auditoria e compliance. |
| **Conformidade e Privacidade** | Mascaramento PAN & SHA-256 | Número de cartão mascarado (`****1234`) na borda e geração de hash SHA-256 determinística para rastreamento sem violar dados sensíveis. |
| **Infraestrutura como Codigo** | Terraform com LocalStack | Código HCL 100% idêntico entre o ambiente local (LocalStack) e a nuvem AWS real, garantindo reprodutibilidade do ambiente. |

---

## 6. Modelagem de Dados Relacional (PostgreSQL)

O esquema relacional é estruturado para suportar alto volume de inserção e consultas temporais ultrarrápidas:

```sql
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 1. TABELA DE USUÁRIOS
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255),
    document VARCHAR(20) UNIQUE,
    metadata JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_users_document ON users (document);

-- 2. TABELA DE TRANSAÇÕES
CREATE TABLE IF NOT EXISTS transactions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    card_hash VARCHAR(64) NOT NULL,
    amount NUMERIC(12, 2) NOT NULL,
    latitude DOUBLE PRECISION NOT NULL,
    longitude DOUBLE PRECISION NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_transactions_user_id ON transactions (user_id);
CREATE INDEX IF NOT EXISTS ix_transactions_card_hash ON transactions (card_hash);
CREATE INDEX IF NOT EXISTS idx_transactions_card_timestamp ON transactions (card_hash, timestamp DESC);
```

### Destaques do Esquema:
* **Chaves Primarias UUID**: Previnem enumeração sequencial e permitem geração de IDs na aplicação antes da inserção.
* **Coluna `metadata` em `JSONB`**: Permite evolução flexível de atributos cadastrais (IPs de cadastro, flags de risco, dispositivos) sem necessidade de migrações frequentes de DDL.
* **Índice Composto `idx_transactions_card_timestamp`**: Otimiza a consulta das últimas transações de um cartão ordenadas por tempo decrescente em complexidade logarítmica.

---

## 7. Tecnologias Utilizadas

| Componente | Tecnologia | Finalidade no Projeto |
| :--- | :--- | :--- |
| **Linguagem** | Python 3.11 | Core de desenvolvimento da API e Worker com tipagem estrita |
| **API Framework** | FastAPI + Uvicorn | Endpoints assíncronos de alta performance e documentação OpenAPI nativa |
| **Validacao de Dados** | Pydantic V2 | Serialização estrita, mascaramento de cartão e validação de contratos |
| **Filas de Mensagens** | AWS SQS & DLQ | Buffer de mensagens assíncronas e garantia de desacoplamento elástico |
| **Cache em Memoria** | Redis 7 (Alpine) | Blacklist de fail-fast, contadores de frequência e coordenadas geográficas |
| **Banco de Dados** | PostgreSQL 15 | Banco relacional durável com suporte nativo a UUIDs e JSONB |
| **Driver de Banco** | Psycopg2 (Nativo) | Pool thread-safe de alta performance com padrão DAO |
| **Infraestrutura / IaC** | Terraform 1.5+ | Provisionamento declarativo de filas, timeouts e políticas de redrive |
| **Simulador de Nuvem** | LocalStack 3.0 | Emulação local completa da API da AWS SQS |
| **Containers** | Docker & Compose | Orquestração reproduzível com healthchecks e isolamento de rede |

---

## 8. Como Executar o Projeto Localmente

### Pré-requisitos
* [Docker](https://www.docker.com/) e Docker Compose instalados
* [Python 3.11+](https://www.python.org/)
* [Terraform](https://www.terraform.io/) ou `terraform-local` (`pip install terraform-local`)

### Passo 1: Clonar o Repositório e Configurar o Ambiente
```bash
# Clone o repositorio
git clone https://github.com/RafaCoelho33/financial_fraud_detection.git
cd financial_fraud_detection

# Configure o arquivo de variaveis de desenvolvimento
cp .env.example .env.dev
```

### Passo 2: Inicializar os Containers
Inicie o ecossistema completo (PostgreSQL, Redis, LocalStack, API e Worker):
```bash
docker compose -f docker-compose.dev.yml up -d --build
```
*O PostgreSQL executa automaticamente o script de DDL (`01-schema.sql`) e seeds de teste (`02-seeds.sql`).*

### Passo 3: Provisionar a Fila SQS via Terraform
No diretório `terraform/`, aplique o provisionamento no LocalStack:
```bash
cd terraform
tflocal init
tflocal apply -auto-approve
cd ..
```

### Passo 4: Executar os Testes Automatizados
Valide a integridade do sistema rodando a suíte de testes:
```bash
python -m unittest tests/test_api.py -v
```

---

## 9. Guia de Teste Pratico da API

### 1. Verificacao de Saude (`/health`)
```bash
curl -X GET http://localhost:8000/health
```
**Resposta Esperada:**
```json
{
  "status": "healthy",
  "services": {
    "database": "connected"
  }
}
```

### 2. Envio de Transacao Financeira (`/v1/transaction`)
Envie uma requisição simulando uma compra com cartão:
```bash
curl -X POST http://localhost:8000/v1/transaction   -H "Content-Type: application/json"   -d '{
    "user_id": "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11",
    "amount": 250.75,
    "currency": "BRL",
    "timestamp": "2026-09-22T19:00:00Z",
    "merchant": {
      "id": "merch_supermarket",
      "category_code": 5411
    },
    "device": {
      "ip_address": "177.138.45.12",
      "device_id": "device_mobile_android",
      "location": {
        "latitude": -23.5505,
        "longitude": -46.6333,
        "city": "Sao Paulo",
        "country": "BR"
      }
    },
    "payment": {
      "method": "credit_card",
      "card_number": "4111 2222 3333 4444"
    }
  }'
```
**Resposta Imediata da API (HTTP 202 Accepted):**
```json
{
  "message": "Transação recebida e enviada para análise.",
  "message_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "status": "PROCESSING"
}
```

### 3. Inspecao dos Logs do Worker
Acompanhe o processamento e auditoria em tempo real:
```bash
docker logs -f fraud_worker_dev
```
**Saída Profissional do Worker:**
```text
INFO:app.worker.consumer:Mensagem recebida da fila SQS [ID: a1b2c3d4-e5f6-7890-abcd-ef1234567890]
INFO:app.worker.consumer:Transacao aprovada | Cartao: ****4444 | Valor: R$ 250.75 | Frequencia: 1/min
INFO:app.worker.consumer:Transacao persistida no PostgreSQL [ID: c9bf9e57-1685-4c89-bafb-ff5af830be8a]
INFO:app.worker.consumer:Mensagem removida da fila SQS com sucesso.
```

---

## 10. Estrutura do Repositorio

```text
financial_fraud_detection/
├── app/
│   ├── core/
│   │   ├── aws.py                 # Factory centralizada de clientes Boto3
│   │   └── config.py              # Configuracoes tipadas via Pydantic-Settings
│   ├── db/
│   │   ├── connection.py          # ThreadedConnectionPool do Psycopg2 & context managers
│   │   └── dao/
│   │       ├── base.py            # BaseDAO com execucao parametrizada de queries
│   │       ├── transaction_dao.py # DAO de transacoes e buscas temporais
│   │       └── user_dao.py        # DAO de usuarios com suporte a JSONB
│   ├── schemas/
│   │   └── transaction.py         # Schemas Pydantic com mascaramento e hashing SHA-256
│   ├── services/
│   │   ├── geo.py                 # Formula de Haversine e calculo de viagem impossivel
│   │   └── sqs.py                 # Publicacao sincronizada na fila do SQS
│   ├── worker/
│   │   └── consumer.py            # Worker analitico com pipeline de regras antifraude
│   └── main.py                    # Aplicacao FastAPI com endpoints /health e /v1/transaction
├── docker/
│   ├── Dockerfile.api             # Container otimizado para o servico FastAPI
│   ├── Dockerfile.worker          # Container otimizado para o Worker de deteccao
│   └── initdb/
│       ├── 01-schema.sql          # DDL de criacao das tabelas e indices
│       └── 02-seeds.sql           # Carga de teste para ambiente de desenvolvimento
├── terraform/
│   ├── providers.tf               # Configuracao do provider AWS com suporte a LocalStack
│   ├── sqs.tf                     # Definicao declarativa da fila principal e DLQ
│   ├── variables.tf               # Parametrizacao de ambiente e regioes
│   └── outputs.tf                 # Exportacao de URLs e ARNs gerados
├── tests/
│   ├── test_api.py                # Testes unitarios automatizados (unittest/pytest)
│   └── test.json                  # Payload de referencia para testes manuais
├── utils/
│   └── peek_queue.py              # Utilitario para inspecao de mensagens na fila SQS
├── docker-compose.dev.yml         # Orquestracao do ecossistema de desenvolvimento
├── docker-compose.prod.yml        # Orquestracao para ambiente de producao
├── requirements.txt               # Dependencias Python fixadas
└── README.md                      # Documentacao tecnica do projeto
```

---

## 11. Autor & Contato

Desenvolvido como projeto de engenharia de software de alta performance, focado em microsserviços, filas distribuídas de mensagens e segurança de dados financeiros.

* **GitHub**: [@RafaCoelho33](https://github.com/RafaCoelho33)
* **LinkedIn**: [Rafael Coelho](https://www.linkedin.com/in/rafael-coelho-15383a241)
