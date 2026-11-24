# The network ids come from the farm's Terraform outputs. make server-plan and make
# server-up read them from farm/infra/terraform and pass them in, so nothing is copied by
# hand and this root never reads the farm's state.

variable "aws_region" {
  description = "AWS region. Must be the farm's region."
  type        = string
  default     = "us-east-1"
}

variable "subnet_id" {
  description = "The farm subnet, from the farm output subnet_id"
  type        = string
}

variable "security_group_id" {
  description = "The farm security group, from the farm output security_group_id"
  type        = string
}

variable "key_name" {
  description = "The farm's EC2 key pair, from the farm output key_name"
  type        = string
}

variable "instance_type" {
  description = "EC2 type for orbit-01. Docker and the server container need 2 GB."
  type        = string
  default     = "t3.small"
}
