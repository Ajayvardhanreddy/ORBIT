# deploy/aws: the server host

Written on Day 1. `terraform validate` passes. It has not been applied yet.

A Terraform root of its own for one instance, `orbit-01`:

- `t3.small`, private address 10.20.1.20, Ubuntu 24.04, encrypted root disk, IMDSv2 required.
- It joins the farm's subnet, security group and key pair. `make server-plan`,
  `make server-up` and `make server-down` read those ids from the farm's Terraform outputs
  and pass them in as variables, so the farm must be up first.
- `bootstrap.sh`, sent as user data, installs Docker and the compose plugin from the Ubuntu
  archive and creates `/var/lib/orbit`. No ORBIT code runs there yet.
- User data holds no secret. Server tokens are generated on the host or copied over SSH on
  standard input, never through Terraform. See `docs/DECISIONS.md`, D-22.
- It adds no security group rule. Port 8080 is reachable from members of the farm's group
  and from nowhere else. The laptop uses an SSH tunnel.

It is a separate root so the server host can be rebuilt or destroyed without touching the
farm, and the other way round.

Make targets that will drive it: `server-plan`, `server-up`, `server-down`, `tunnel`. Applying
and destroying wait for the owner's yes.
