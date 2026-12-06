# Hive VM

## Oracle Cloud, one click (Always Free)

[Deploy to Oracle Cloud](https://cloud.oracle.com/resourcemanager/stacks/create?zipUrl=https://github.com/agenticaiuw/hive/releases/download/latest/Hive-Oracle.zip) is how people get a free, always-on Hive Server without keeping a computer on. The iPhone app's **Set up a free server** button opens it too. The owner only signs in:

1. **Oracle.** Resource Manager opens the stack (`terraform/`, published on every release as `Hive-Oracle.zip`) in their own tenancy and fills in tenancy, compartment and region. The form asks only which AI to start with (Claude Code or Codex). They tap **Create**.
2. **Tailscale.** When the job finishes, the stack's **Finish setting up Hive** button opens a private page on the new VM (`http://<ip>/<random token>`). It shows install progress, then Tailscale's sign-in for the server. Signing in with the same account as their phone puts the server on their tailnet as `hive`. The page then closes itself and port 80 shuts.
3. **Claude or ChatGPT.** The phone finds the server by itself. Its dashboard leads with "Connect your AI", which runs the sign-in on the server.

What's in `terraform/`:

- `main.tf` creates a VCN, a public subnet and a `VM.Standard.A1.Flex` Ubuntu 24.04 VM (2 OCPUs, 12 GB: the whole Always Free Arm allowance). It looks up the image and availability domain itself, and passes the claim token and AI choice as instance metadata. SSH stays closed unless a key and source CIDR are given.
- `bootstrap.py` is the VM's cloud-init user data. It installs Hive the way `sudo ./hive-server` does: its own `hive` user, `/var/lib/hive`, the same systemd service, and Claude Code and Codex in `bin/`. It also serves the one-time setup page. Its log is `/var/log/hive-bootstrap.log`.
- `schema.yaml` is the Resource Manager form and its **Finish setup** button.

Things people may hit:

- *Out of host capacity* when creating the VM: Arm (A1) VMs are often sold out on free accounts. Pick another availability domain under **Advanced** and apply again, or set **VM** to `VM.Standard.E2.1.Micro`, the other Always Free VM (AMD, 1 GB, given 4 GB of swap by `bootstrap.py`), which is almost always available. Upgrading to Pay As You Go also helps, but free-trial accounts can't be charged at all, so the micro is the no-risk route.
- Always Free covers 2 Arm OCPUs and 12 GB in total. If the tenancy already runs A1 VMs, lower OCPUs and memory under **Advanced**, or the extra is billed.

## Terraform from Cloud Shell

`provision.sh` runs the same configuration from Oracle Cloud Shell (paste it in) for people who'd rather see the plan. It checks for an existing A1 VM, asks for the compartment and AI, applies, and prints the setup link. This keeps every club member's VM in their own tenancy. The club repository supplies the configuration and never holds credentials or Terraform state.
