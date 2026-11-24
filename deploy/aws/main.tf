# orbit-01, the host for orbit-server. It sits in the farm's subnet with a security group
# of its own, not the farm's. The server must hold no network path into the cell
# (docs/DECISIONS.md D-15 and D-27): the farm's group admits only its own members, and
# orbit-01 is not one. The agent and the executor on the controller connect out to 8080.
# The laptop reaches the server through an SSH tunnel (make tunnel).

resource "aws_security_group" "server" {
  name        = "orbit-server-sg"
  description = "orbit-01: 8080 from the controller, SSH from the operator"
  vpc_id      = var.vpc_id

  tags = { Name = "orbit-server-sg" }
}

resource "aws_vpc_security_group_ingress_rule" "api_from_controller" {
  security_group_id = aws_security_group.server.id
  description       = "orbit API from the farm controller only"

  cidr_ipv4   = "${var.controller_ip}/32"
  from_port   = 8080
  to_port     = 8080
  ip_protocol = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  security_group_id = aws_security_group.server.id
  description       = "SSH only from the operator's /32"

  cidr_ipv4   = var.allowed_ssh_cidr
  from_port   = 22
  to_port     = 22
  ip_protocol = "tcp"
}

# Out: package downloads, container images, and the model endpoint on 443. The farm's
# group still refuses anything from here, because orbit-01 is not a member.
resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.server.id
  description       = "Outbound for packages, images and the model endpoint"

  cidr_ipv4   = "0.0.0.0/0"
  ip_protocol = "-1"
}

data "aws_ssm_parameter" "ubuntu_2404" {
  name = "/aws/service/canonical/ubuntu/server/noble/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

resource "aws_instance" "server" {
  ami                         = data.aws_ssm_parameter.ubuntu_2404.value
  instance_type               = var.instance_type
  subnet_id                   = var.subnet_id
  private_ip                  = "10.20.1.20"
  associate_public_ip_address = true
  key_name                    = var.key_name
  vpc_security_group_ids      = [aws_security_group.server.id]

  metadata_options {
    http_tokens = "required"
  }

  # Docker images and the evidence database live here.
  root_block_device {
    volume_type = "gp3"
    volume_size = 16
    encrypted   = true
  }

  # User data holds no secret (docs/DECISIONS.md D-22). Server tokens are made on the host
  # or copied over SSH on standard input, never through Terraform.
  user_data_replace_on_change = true
  user_data                   = file("${path.module}/bootstrap.sh")

  # The AMI lookup follows Canonical's newest image. Without this, every new image would
  # plan to replace the host and its evidence database.
  lifecycle {
    ignore_changes = [ami]
  }

  tags = {
    Name = "orbit-01"
    Role = "server"
  }
}
