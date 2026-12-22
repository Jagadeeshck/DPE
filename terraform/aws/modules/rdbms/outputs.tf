output "endpoint" {
  value = aws_db_instance.this.endpoint
}

# ARN of the RDS-managed master secret, a reference only. Null when password_secret_ref is used.
output "master_user_secret_arn" {
  value = try(aws_db_instance.this.master_user_secret[0].secret_arn, null)
}
