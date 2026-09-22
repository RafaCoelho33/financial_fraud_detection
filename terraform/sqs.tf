# 1. Dead Letter Queue (DLQ) - Retenção de 14 dias para mensagens com erro
resource "aws_sqs_queue" "transactions_dlq" {
  name                      = "${var.queue_name}-dlq"
  message_retention_seconds = 1209600
}

# 2. Fila Principal de Transações
resource "aws_sqs_queue" "transactions_queue" {
  name                       = var.queue_name
  visibility_timeout_seconds = 30
  message_retention_seconds  = 86400

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.transactions_dlq.arn
    maxReceiveCount     = var.max_receive_count
  })
}
