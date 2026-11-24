terraform {
  required_version = ">= 1.7.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = var.aws_region

  # The same Project tag as the farm, so make lab-stop and lab-status cover this host too.
  default_tags {
    tags = {
      Project   = "slurm-eda-lab"
      ManagedBy = "terraform"
    }
  }
}
