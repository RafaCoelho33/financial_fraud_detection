COMPOSE = docker compose -f docker-compose.dev.yml

.PHONY: up down reset logs test test-integration lint format simulate peek peek-dlq tf-apply

up:
	$(COMPOSE) up -d --build
	$(MAKE) tf-apply

down:
	$(COMPOSE) down

reset:
	$(COMPOSE) down -v
	$(MAKE) up

logs:
	$(COMPOSE) logs -f api worker

test:
	python -m pytest tests/unit -v --cov=app --cov-report=term-missing

test-integration:
	python -m pytest tests/integration -v -m integration

lint:
	ruff check app tests scripts utils
	ruff format --check app tests scripts utils

format:
	ruff check --fix app tests scripts utils
	ruff format app tests scripts utils

simulate:
	python scripts/simulate_traffic.py

peek:
	python -m utils.peek_queue

peek-dlq:
	python -m utils.peek_queue --dlq

tf-apply:
	cd terraform && tflocal init && tflocal apply -auto-approve
