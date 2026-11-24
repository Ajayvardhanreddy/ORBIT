# orbit-01, the host for orbit-server. It joins the farm's subnet and security group and
# adds no rule of its own: port 8080 is reachable only from members of the farm's group.
# The laptop reaches it through an SSH tunnel (make tunnel).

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
  vpc_security_group_ids      = [var.security_group_id]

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
