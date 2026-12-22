# The network values come from the farm's Terraform outputs. make server-plan and make
# server-up read them from farm/infra/terraform and pass them in, so nothing is copied by
# hand and this root never reads the farm's state.

variable "aws_region" {
  description = "AWS region. Must be the farm's region."
  type        = string
  default     = "us-east-1"
}

variable "vpc_id" {
  description = "The farm VPC, from the farm output vpc_id"
  type        = string
}

variable "subnet_id" {
  description = "The farm subnet, from the farm output subnet_id"
  type        = string
}

variable "key_name" {
  description = "The farm's EC2 key pair, from the farm output key_name"
  type        = string
}

variable "allowed_ssh_cidr" {
  description = "The operator's address for SSH, from the farm output allowed_ssh_cidr. A /32."
  type        = string
  # Sensitive so plans and applies never print the operator's address.
  sensitive = true

  validation {
    condition = (
      can(cidrnetmask(var.allowed_ssh_cidr)) &&
      endswith(var.allowed_ssh_cidr, "/32") &&
      var.allowed_ssh_cidr != "0.0.0.0/0"
    )
    error_message = "allowed_ssh_cidr must be a single-host CIDR ending in /32."
  }
}

variable "controller_ip" {
  description = "The farm controller, where the agent and the executor run. Only it may reach 8080."
  type        = string
  default     = "10.20.1.10"
}

variable "instance_type" {
  description = "EC2 type for orbit-01. Docker and the server container need 2 GB."
  type        = string
  default     = "t3.small"
}
