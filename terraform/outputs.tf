output "transactions_queue_url" {
  description = "URL da fila principal"
  value       = aws_sqs_queue.transactions_queue.id
}

output "transactions_queue_arn" {
  description = "ARN da fila principal"
  value       = aws_sqs_queue.transactions_queue.arn
}

output "transactions_dlq_url" {
  description = "URL da fila DLQ"
  value       = aws_sqs_queue.transactions_dlq.id
}

output "transactions_dlq_arn" {
  description = "ARN da fila DLQ"
  value       = aws_sqs_queue.transactions_dlq.arn
}
