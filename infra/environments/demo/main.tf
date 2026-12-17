terraform {
  required_version = ">= 1.10.0, < 2.0.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
  }
  backend "s3" {
    use_lockfile = true
    encrypt      = true
  }
}

provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project     = "launchcontrol"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}

variable "aws_account_id" { type = string }
variable "aws_region" { type = string }
variable "environment" { type = string }
variable "ecr_repository_url" { type = string }
variable "initial_image_digest" { type = string }
variable "acm_certificate_arn" { type = string }

locals {
  name_prefix = "launchcontrol-${var.environment}"
}

module "network" {
  source      = "../../modules/network"
  name_prefix = local.name_prefix
}

module "database" {
  source               = "../../modules/database"
  name_prefix          = local.name_prefix
  private_subnet_ids   = module.network.private_subnet_ids
  db_security_group_id = module.network.db_sg_id
}

module "identities" {
  source          = "../../modules/identities"
  name_prefix     = local.name_prefix
  aws_account_id  = var.aws_account_id
  aws_region      = var.aws_region
  db_secret_arn   = module.database.db_secret_arn
  ecs_cluster_arn = module.service.cluster_arn
}

module "service" {
  source               = "../../modules/service"
  name_prefix          = local.name_prefix
  environment          = var.environment
  vpc_id               = module.network.vpc_id
  public_subnet_ids    = module.network.public_subnet_ids
  private_subnet_ids   = module.network.private_subnet_ids
  alb_sg_id            = module.network.alb_sg_id
  ecs_sg_id            = module.network.ecs_sg_id
  ecr_repository_url   = var.ecr_repository_url
  initial_image_digest = var.initial_image_digest
  acm_certificate_arn  = var.acm_certificate_arn
  execution_role_arn   = module.identities.ecs_execution_role_arn
  task_role_arn        = module.identities.ecs_task_role_arn
  db_secret_arn        = module.database.db_secret_arn
}
