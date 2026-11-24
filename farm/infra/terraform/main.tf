# ---------------------------------------------------------------------------
# AMI lookup: latest Ubuntu 24.04 LTS (noble), x86_64, from Canonical's
# published SSM parameter. Using this instead of a hardcoded ami-xxxx means we
# always get the current patched image and it works in any region.
# ---------------------------------------------------------------------------
data "aws_ssm_parameter" "ubuntu_2404" {
  name = "/aws/service/canonical/ubuntu/server/noble/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

# ---------------------------------------------------------------------------
# Network: one VPC -> one public subnet -> internet gateway -> route table.
# This is the private network the cluster lives on (10.20.0.0/16).
# ---------------------------------------------------------------------------
resource "aws_vpc" "slurm" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_support   = true # lets instances resolve DNS at all
  enable_dns_hostnames = true # gives instances DNS names

  tags = { Name = "slurm-eda-vpc" }
}

# The door between our VPC and the public internet (for apt / package downloads
# and for us to SSH in). Without it, the subnet is fully isolated.
resource "aws_internet_gateway" "slurm" {
  vpc_id = aws_vpc.slurm.id
  tags   = { Name = "slurm-eda-igw" }
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.slurm.id
  cidr_block              = "10.20.1.0/24"
  map_public_ip_on_launch = true # instances get a public IP automatically
  availability_zone       = "${var.aws_region}a"

  tags = { Name = "slurm-eda-public" }
}

# A route table is the subnet's "how do I reach X" map. This one says:
# everything not inside the VPC (0.0.0.0/0) goes out through the internet gateway.
resource "aws_route_table" "public" {
  vpc_id = aws_vpc.slurm.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.slurm.id
  }

  tags = { Name = "slurm-eda-public-rt" }
}

resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}

# ---------------------------------------------------------------------------
# Security group = stateful virtual firewall around the instances.
# ---------------------------------------------------------------------------
resource "aws_security_group" "slurm" {
  name        = "slurm-eda-sg"
  description = "Security group for SLURM learning cluster"
  vpc_id      = aws_vpc.slurm.id

  tags = { Name = "slurm-eda-sg" }
}

# SSH only from YOUR IP. This is the single rule standing between the internet
# and port 22 on your nodes — hence allowed_ssh_cidr has no default.
resource "aws_vpc_security_group_ingress_rule" "ssh" {
  security_group_id = aws_security_group.slurm.id
  description       = "SSH only from my public IP"

  cidr_ipv4   = var.allowed_ssh_cidr
  from_port   = 22
  to_port     = 22
  ip_protocol = "tcp"
}

# Allow ALL traffic between members of this same security group. SLURM/MUNGE use
# several ports; rather than enumerate them, we trust intra-cluster traffic.
# Note: this references the SG itself, NOT a CIDR — so it only covers our nodes.
resource "aws_vpc_security_group_ingress_rule" "cluster_internal" {
  security_group_id = aws_security_group.slurm.id
  description       = "Allow all traffic between cluster members"

  referenced_security_group_id = aws_security_group.slurm.id
  ip_protocol                  = "-1" # -1 = all protocols/ports
}

# Outbound: allow everything (needed for apt updates, SSM, etc.).
resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.slurm.id
  description       = "Allow outbound package downloads and updates"

  cidr_ipv4   = "0.0.0.0/0"
  ip_protocol = "-1"
}

# ---------------------------------------------------------------------------
# Key pair: uploads our PUBLIC key so we can SSH in as 'ubuntu' with no password.
# ---------------------------------------------------------------------------
resource "aws_key_pair" "slurm" {
  key_name   = "slurm-eda-lab"
  public_key = file(pathexpand(var.public_key_path))
}

# ---------------------------------------------------------------------------
# Instances. Static private IPs so /etc/hosts is stable and predictable.
# One map names every host. The instances and /etc/hosts are both built from it.
# ---------------------------------------------------------------------------
locals {
  controller = { name = "controller", ip = "10.20.1.10" }

  compute = {
    "compute-01" = "10.20.1.11"
    "compute-02" = "10.20.1.12"
    "compute-03" = "10.20.1.13"
    "compute-04" = "10.20.1.14"
  }

  hosts = merge({ (local.controller.name) = local.controller.ip }, local.compute)

  # Lines for /etc/hosts, one per host, in a fixed order.
  hosts_lines = join("\n", [for name in sort(keys(local.hosts)) : "${local.hosts[name]} ${name}"])

  # The bootstrap templates take hostnames, addresses and these files from the
  # repository, and nothing else. No secret ever goes into user data (D-22).
  # tests/test_farm.py holds the list of allowed inputs.
  farm_dir        = "${path.module}/../.."
  slurm_conf      = trimsuffix(file("${local.farm_dir}/config/slurm.conf"), "\n")
  cgroup_conf     = trimsuffix(file("${local.farm_dir}/config/cgroup.conf"), "\n")
  slurmdbd_conf   = trimsuffix(file("${local.farm_dir}/config/slurmdbd.conf"), "\n")
  mariadb_cnf     = trimsuffix(file("${local.farm_dir}/config/mariadb-farm.cnf"), "\n")
  rsyslog_remote  = trimsuffix(file("${local.farm_dir}/config/rsyslog-remote.conf"), "\n")
  rsyslog_forward = trimsuffix(file("${local.farm_dir}/config/rsyslog-forward.conf"), "\n")
  orbit_probe     = trimsuffix(file("${local.farm_dir}/../sbin/orbit-probe"), "\n")
  healthcheck     = trimsuffix(file("${local.farm_dir}/scripts/slurm-healthcheck.sh"), "\n")
}

resource "aws_instance" "controller" {
  ami                         = data.aws_ssm_parameter.ubuntu_2404.value
  instance_type               = var.controller_instance_type
  subnet_id                   = aws_subnet.public.id
  private_ip                  = local.controller.ip
  associate_public_ip_address = true
  key_name                    = aws_key_pair.slurm.key_name
  vpc_security_group_ids      = [aws_security_group.slurm.id]

  metadata_options {
    http_tokens = "required" # enforce IMDSv2 (blocks a class of SSRF creds theft)
  }

  # slurmctld, slurmdbd, MariaDB and the forwarded logs of four nodes live here.
  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
  }

  # A changed bootstrap rebuilds the host. Nothing is fixed on a node by hand.
  # User data is gzipped because EC2 caps it at 16 KB and the compute bootstrap is close
  # to that. cloud-init unpacks it. tests/test_farm.py checks the compressed size.
  user_data_replace_on_change = true
  user_data_base64 = base64gzip(templatefile("${local.farm_dir}/bootstrap/controller.sh.tftpl", {
    hostname       = local.controller.name
    hosts_lines    = local.hosts_lines
    slurm_conf     = local.slurm_conf
    cgroup_conf    = local.cgroup_conf
    slurmdbd_conf  = local.slurmdbd_conf
    mariadb_cnf    = local.mariadb_cnf
    rsyslog_remote = local.rsyslog_remote
  }))

  # The AMI lookup follows Canonical's newest image. Without this, every new image
  # would plan to replace the whole cluster.
  lifecycle {
    ignore_changes = [ami]
  }

  tags = {
    Name = "slurm-controller"
    Role = "controller"
  }
}

resource "aws_instance" "compute" {
  for_each = local.compute

  ami                         = data.aws_ssm_parameter.ubuntu_2404.value
  instance_type               = var.compute_instance_type
  subnet_id                   = aws_subnet.public.id
  private_ip                  = each.value
  associate_public_ip_address = true
  key_name                    = aws_key_pair.slurm.key_name
  vpc_security_group_ids      = [aws_security_group.slurm.id]

  metadata_options {
    http_tokens = "required"
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 8
    encrypted   = true
  }

  user_data_replace_on_change = true
  user_data_base64 = base64gzip(templatefile("${local.farm_dir}/bootstrap/compute.sh.tftpl", {
    hostname        = each.key
    hosts_lines     = local.hosts_lines
    slurm_conf      = local.slurm_conf
    cgroup_conf     = local.cgroup_conf
    healthcheck     = local.healthcheck
    rsyslog_forward = local.rsyslog_forward
    orbit_probe     = local.orbit_probe
  }))

  lifecycle {
    ignore_changes = [ami]
  }

  tags = {
    Name = each.key
    Role = "compute"
  }
}
