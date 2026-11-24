output "public_ip" {
  description = "Public IP of orbit-01, for SSH and make tunnel"
  value       = aws_instance.server.public_ip
}

output "private_ip" {
  description = "Private IP of orbit-01. The agent and the executor reach the server here."
  value       = aws_instance.server.private_ip
}
