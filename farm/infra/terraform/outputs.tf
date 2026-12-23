output "controller_public_ip" {
  description = "Public IP of the controller (SSH here)"
  value       = aws_instance.controller.public_ip
}

output "controller_private_ip" {
  description = "Private IP of the controller (used inside the cluster)"
  value       = aws_instance.controller.private_ip
}

output "compute_public_ips" {
  description = "Public IPs of the compute nodes"
  value = {
    for name, instance in aws_instance.compute :
    name => instance.public_ip
  }
}

output "ssh_commands" {
  description = "Copy-paste SSH commands for each node"
  value = merge(
    { controller = "ssh -i ~/.ssh/slurm-lab ubuntu@${aws_instance.controller.public_ip}" },
    {
      for name, instance in aws_instance.compute :
      name => "ssh -i ~/.ssh/slurm-lab ubuntu@${instance.public_ip}"
    },
  )
}

# The server host in deploy/aws joins the farm's subnet with its own security group.
# make server-plan and make server-up pass these outputs to it.
output "vpc_id" {
  description = "Id of the farm VPC"
  value       = aws_vpc.slurm.id
}

output "subnet_id" {
  description = "Id of the farm subnet"
  value       = aws_subnet.public.id
}

output "security_group_id" {
  description = "Id of the farm security group"
  value       = aws_security_group.slurm.id
}

output "key_name" {
  description = "Name of the EC2 key pair the farm uses"
  value       = aws_key_pair.slurm.key_name
}

# Sensitive so apply does not print the operator's address. `terraform output -raw` still
# returns it for make server-plan.
output "allowed_ssh_cidr" {
  description = "The operator's /32, reused for SSH to the server host"
  value       = var.allowed_ssh_cidr
  sensitive   = true
}
