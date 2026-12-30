output "database_address" {
  value = aws_db_instance.this.address
}

output "database_owner_secret_arn" {
  value = aws_db_instance.this.master_user_secret[0].secret_arn
}

output "redis_address" {
  value = aws_elasticache_replication_group.this.primary_endpoint_address
}

output "image_repositories" {
  value = { for name, repository in aws_ecr_repository.images : name => repository.repository_url }
}

output "application_secret_arn" {
  value = aws_secretsmanager_secret.app.arn
}
