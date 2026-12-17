variable "name_prefix" { type = string }
variable "private_subnet_ids" { type = list(string) }
variable "db_security_group_id" { type = string }
variable "db_name" {
  type    = string
  default = "requests"
}

resource "aws_db_subnet_group" "this" {
  name       = "${var.name_prefix}-db-subnets"
  subnet_ids = var.private_subnet_ids
}

resource "aws_secretsmanager_secret" "db_url" {
  name = "${var.name_prefix}/database_url"
}

resource "aws_db_instance" "postgres" {
  identifier             = "${var.name_prefix}-pg17"
  engine                 = "postgres"
  engine_version         = "17.2"
  instance_class         = "db.t4g.micro"
  allocated_storage      = 20
  storage_encrypted      = true
  db_name                = var.db_name
  username               = "launchcontrol_app"
  manage_master_user_password = true
  publicly_accessible    = false
  db_subnet_group_name   = aws_db_subnet_group.this.name
  vpc_security_group_ids = [var.db_security_group_id]
  skip_final_snapshot    = false
  final_snapshot_identifier = "${var.name_prefix}-final-snapshot"
}

output "db_endpoint" { value = aws_db_instance.postgres.endpoint }
output "db_secret_arn" { value = aws_secretsmanager_secret.db_url.arn }
