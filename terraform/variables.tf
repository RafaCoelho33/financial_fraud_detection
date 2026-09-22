variable "aws_region" {
  description = "Região da AWS"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Ambiente de deploy (dev ou prod)"
  type        = string
  default     = "dev"
}

variable "is_local" {
  description = "Define se o destino é o LocalStack (true) ou a AWS real (false)"
  type        = bool
  default     = true
}

variable "localstack_endpoint" {
  description = "Endpoint do LocalStack para ambiente local"
  type        = string
  default     = "http://localhost:4566"
}

variable "queue_name" {
  description = "Nome base da fila de transações financeiras"
  type        = string
  default     = "financial-transactions-queue"
}

variable "max_receive_count" {
  description = "Quantidade de tentativas de processamento antes de mover a mensagem para a DLQ"
  type        = number
  default     = 3
}
