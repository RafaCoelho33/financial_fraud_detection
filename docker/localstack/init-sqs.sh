#!/usr/bin/env bash
set -euo pipefail

echo "[localstack-init] Provisionando filas SQS (DLQ + fila principal com RedrivePolicy)..."

DLQ_NAME="financial-transactions-queue-dlq"
MAIN_QUEUE_NAME="financial-transactions-queue"

DLQ_URL=$(awslocal sqs create-queue \
  --queue-name "$DLQ_NAME" \
  --attributes MessageRetentionPeriod=1209600 \
  --query 'QueueUrl' --output text)

DLQ_ARN=$(awslocal sqs get-queue-attributes \
  --queue-url "$DLQ_URL" \
  --attribute-names QueueArn \
  --query 'Attributes.QueueArn' --output text)

REDRIVE_POLICY="{\"deadLetterTargetArn\":\"${DLQ_ARN}\",\"maxReceiveCount\":\"3\"}"

awslocal sqs create-queue \
  --queue-name "$MAIN_QUEUE_NAME" \
  --attributes VisibilityTimeout=30,MessageRetentionPeriod=86400,RedrivePolicy="$REDRIVE_POLICY" >/dev/null

echo "[localstack-init] Filas '${DLQ_NAME}' e '${MAIN_QUEUE_NAME}' prontas."
