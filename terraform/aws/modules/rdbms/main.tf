terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

locals {
  tags = {
    dpe_tenant      = var.dpe_tenant
    dpe_project     = var.dpe_project
    dpe_environment = var.dpe_environment
  }
}

data "aws_secretsmanager_secret_version" "password" {
  count     = var.password_secret_ref == null ? 0 : 1
  secret_id = var.password_secret_ref
}

resource "aws_db_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.subnet_ids
  tags       = local.tags
}

resource "aws_db_instance" "this" {
  identifier                  = var.name
  engine                      = var.engine
  instance_class              = var.instance_class
  allocated_storage           = var.allocated_storage
  username                    = var.username
  manage_master_user_password = var.password_secret_ref == null ? true : null
  password                    = var.password_secret_ref == null ? null : data.aws_secretsmanager_secret_version.password[0].secret_string
  db_subnet_group_name        = aws_db_subnet_group.this.name
  vpc_security_group_ids      = var.security_group_ids
  publicly_accessible         = var.public_access
  storage_encrypted           = true
  backup_retention_period     = 7
  skip_final_snapshot         = false
  final_snapshot_identifier   = "${var.name}-final"
  tags                        = local.tags
}
