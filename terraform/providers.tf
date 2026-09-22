terraform {
  required_version = ">= 1.5.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region                      = var.aws_region
  skip_credentials_validation = var.is_local
  skip_metadata_api_check     = var.is_local
  skip_requesting_account_id  = var.is_local

  dynamic "endpoints" {
    for_each = var.is_local ? [1] : []
    content {
      sqs        = var.localstack_endpoint
      lambda     = var.localstack_endpoint
      apigateway = var.localstack_endpoint
      s3         = var.localstack_endpoint
    }
  }

  default_tags {
    tags = {
      Project     = "FinancialFraudDetector"
      Environment = var.environment
      ManagedBy   = "Terraform"
    }
  }
}
