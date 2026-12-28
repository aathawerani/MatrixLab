# Local Hyper-V lab

Status: **implemented and built** (27 November 2026). The first automated build completed
without failures and a repeated run converges.

A disposable single-VM environment on a Windows 11 Pro laptop (8 cores, about 32 GB RAM). It
exists to test the Ansible roles, GitLab upgrades and the GitLab operating policy before they
reach a real environment.

| | |
|---|---|
| Topology | `environments/hyperv/lab/topology.yml` |
| What runs | GitLab CE with its bundled database, GitLab Runner, Nextcloud with its own database, Mattermost Team Edition with its own database, OpenProject with its own database, Zammad with its own database and search engine, and Docker, on one VM |
| How it is built | `bash scripts/lab/build.sh`, run on the VM itself |
| Differences from the cloud reference | one VM instead of three; bundled database instead of a separate PostgreSQL VM; its own private CA; Ansible connects locally instead of over SSH |

## What is automated and what is not

| Step | How |
|---|---|
| Hyper-V switch, NAT, VM creation, Ubuntu installation | By hand (below). PowerShell provisioning and Ubuntu Autoinstall are designed, not implemented. |
| Root disk extension, Docker, GitLab, private CA and certificate, Runner, package holds | `scripts/lab/build.sh` (Ansible roles) |
| GitLab `root` password, administrator API token, Runner registration | `scripts/lab/build.sh`: generated on the VM and kept in root-only files (`bootstrap` and `registration.automatic` in the topology) |
| Nextcloud with its database, administrator and database passwords, the Team folders app | `scripts/lab/build.sh`: passwords are generated on the VM (`/etc/matrix-platform`, root only) |
| Groups, the Team folder, areas and permissions inside Nextcloud | `nextcloud/configure.py` (see `nextcloud/README.md`) |
| Mattermost Team Edition (open source) with its database on `http://10.250.10.11:8065` | `scripts/lab/build.sh`: the database password is generated on the VM; administered with `sudo docker exec mattermost-app-1 mmctl --local` |
| OpenProject with its database on `http://10.250.10.11:8085` | `scripts/lab/build.sh`: the database password, the application secret and the password of `admin` are generated on the VM (`/etc/matrix-platform/openproject-admin-password`); the first start takes several minutes |
| Zammad (support desk) on `http://10.250.10.11:8087` | `scripts/lab/build.sh`: its own PostgreSQL, Redis, memcached and a small Elasticsearch (512 MB heap); the database password is generated on the VM; the first start downloads about 2 GB and takes ten minutes or more. The build refuses a first start with less than 3 GB of memory free (`app_settings.zammad.search: false` needs about 1 GB less) |
| Test mail server on ports 3025 (SMTP) and 3143 (IMAP) | `scripts/lab/build.sh`: GreenMail in one container. It accepts any address and any password and delivers nothing outside the lab; Zammad reads `support@acme.example` there and the simulation plays the customers. Labs only: the role refuses a topology without `app_settings.testmail.lab_only: true` |
| A local model on `http://10.250.10.11:11434` | `scripts/lab/build.sh`: Ollama in one container with the model named in the topology (`app_settings.ollama.models`, `qwen3.5:4b` on the lab). The first run downloads about 4 GB for the server and 3.4 GB for the model. Pipeline jobs ask it to compare rule statements; it takes about 4.5 GB of memory while it answers and frees it five minutes later. It has no sign-in and is reachable on the lab network only. Choosing a model for another machine: `configuration/roles/ollama/README.md` |
| Example tickets in Zammad | `sudo python3 zammad/demo.py --config gitlab/platform.example.yml`: made-up people of each customer and seven tickets in different states; it asks at a hidden prompt for one password for them and the example agents. `--remove` takes them away |
| Groups, teams, projects, branch rules inside GitLab | OpenTofu, `gitlab/opentofu/run.sh` (see `gitlab/README.md`) |
| Trusting the lab CA on the Windows host | By hand (below) |

## Host setup (done once, by hand)

- Hyper-V enabled; VM files under `D:\MatrixLab\`.
- Internal switch `MatrixLab-Internal`; host adapter `10.250.10.1/24`.
- Windows NAT `MatrixLab-NAT` for `10.250.10.0/24`. VMs are not exposed to the physical network.
- VM `matrix-vm01`, `10.250.10.11`: Generation 2, 2 vCPU, memory 8 GB at start, growing with dynamic memory (about 15 GB in use once all five applications run; about 12 GB without Zammad), 80 GB disk,
  Ubuntu Server 24.04 with OpenSSH, static address, DNS `1.1.1.1` and `8.8.8.8`.
- A checkpoint of the freshly installed VM, exported as a reusable base image:
  `Export-VMSnapshot -VMName <vm> -Name <checkpoint> -Path D:\MatrixLab\Backups\ubuntu-24.04-base`.

## Build

On the VM:

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/<owner>/<repository>.git ~/matrixlab
cd ~/matrixlab && bash scripts/lab/build.sh
```

On a network that blocks outside DNS servers the VM cannot resolve names. `bash
scripts/lab/dns.sh office <address>` points it at that network's own server (and remembers the
address on the VM); `bash scripts/lab/dns.sh home` goes back to the public ones. A rebuild
from the clean checkpoint loses the saved address; give it again, or start the proof run with
`MATRIX_LAB_DNS=<address>`, which saves it.

The lab holds the service restarts that follow Ubuntu's automatic updates
(`hold_service_restarts` in the topology): a few minutes after a boot an update used to restart
GitLab, and whatever was running against it failed with "connection refused". Updates are
still installed; restarting the VM now and then puts them into use.

The script also checks the containers, because the VM resolving names is not enough: pipeline
jobs and the applications run in containers. It stops with an explanation when the DNS server's
address lies inside one of Docker's own networks, and it asks a container to resolve a name
when an image that can is on the machine. The lab keeps Docker in `10.251.0.0/16`
(`docker_network` in `environments/hyperv/lab/topology.yml`), away from the `172.16.0.0/12`
and `192.168.0.0/16` addresses that office and home networks use; if a network you meet uses
`10.251.x.x`, choose another range there and run `bash scripts/lab/build.sh`
(`documentation/topology-model.md`, "The addresses Docker uses on the machines").

To build and prove everything in one run (about an hour, lab only: it applies without asking
and writes simulation data), use `bash scripts/lab/prove.sh` instead of the last command. It
runs the build, applies the structure of all five applications, runs the independent checker,
loads the example roadmap and writes its index, runs the simulations, and ends with `PROVED`
or `NOT PROVED`. The steps it runs are listed below.

The build script installs Ansible, renders the topology and applies the site playbook to the machine
it runs on. It refuses to run if the machine's hostname is not the one in the topology. It is
safe to re-run; a second run should report no changes.

Then:

1. Read the generated `root` password once: `sudo cat /etc/gitlab/matrix-root-password`.
   (On a VM where GitLab was installed before this was automated, set one with
   `sudo gitlab-rake "gitlab:password:reset[root]"` instead.)
2. Trust the lab CA on the Windows host (next section) and sign in.
3. Apply the GitLab operating policy:
   `sudo bash gitlab/opentofu/run.sh plan gitlab/platform.example.yml`, then `apply`.
4. Check it independently: `sudo python3 gitlab/configure.py plan --config gitlab/platform.example.yml`
   should report nothing to change.
5. Prove the rules: `sudo python3 gitlab/simulate.py --config gitlab/platform.example.yml`
   (takes 15 to 20 minutes; the runner must be able to reach Docker Hub and PyPI).

6. Build the documentation structure in Nextcloud:
   `sudo python3 nextcloud/configure.py plan --config gitlab/platform.example.yml`, then `apply`.

Nextcloud answers on `http://10.250.10.11:8081` from the Windows host (plain HTTP: a
disposable lab on an internal switch). Its administrator is `ncadmin`; the password is in
`/etc/matrix-platform/nextcloud-admin-password`. The administrator is in no team and so sees
no Team folder; to look at the structure, give an example user a password
(`sudo docker exec -it -u www-data nextcloud-app-1 php occ user:resetpassword lee`) and sign
in as that user.

The administrator token used by step 3 is in `/etc/gitlab/matrix-admin-token`, valid for 90
days. To replace it, delete the file and run the build again.

Once a commit is proven here, a real GitLab follows
`documentation/runbooks/gitlab-operating-policy-rollout.md`.

## Reaching GitLab from the Windows host

The host is on the lab network, so no tunnel is needed.

1. Copy the CA certificate (public part only):
   `scp <user>@10.250.10.11:/etc/gitlab/trusted-certs/matrix-dev-private-ca.crt $env:USERPROFILE\matrixlab-ca.crt`
2. Compare its SHA-256 fingerprint with the one printed on the VM by
   `openssl x509 -in /etc/gitlab/trusted-certs/matrix-dev-private-ca.crt -noout -fingerprint -sha256`.
3. `Import-Certificate -FilePath $env:USERPROFILE\matrixlab-ca.crt -CertStoreLocation Cert:\LocalMachine\Root`
4. Add `10.250.10.11 gitlab.matrixlab.internal` to `C:\Windows\System32\drivers\etc\hosts`.
   Check first that the file ends with a line break; appending to a file that does not joins the
   new entry onto the last existing line and breaks both.

Windows tools that use the system TLS library (`curl.exe`, Git configured for the Windows
certificate store) refuse a private CA because it publishes no revocation list. Use
`curl.exe --ssl-no-revoke`, and `git config --global http.schannelCheckRevoke false` for Git over
HTTPS. Browsers and Git over SSH are not affected.

Rebuilding the VM creates a new CA: remove the old certificate from the Windows trust store and
repeat the steps.

## Creating another VM from the base image

A copied VM is an identical twin. After `Import-VM -Copy -GenerateNewId`, change:

| Identity | Command on the new VM |
|---|---|
| Hostname | `sudo hostnamectl set-hostname <name>` |
| IP address | edit `/etc/netplan/*.yaml`, then `sudo netplan apply` |
| Machine ID | `sudo rm /etc/machine-id && sudo systemd-machine-id-setup` |
| SSH host keys | `sudo rm /etc/ssh/ssh_host_* && sudo dpkg-reconfigure openssh-server` |

The root disk is extended by the `common` role (`extend_root_lvm: true` in the topology).

## Not done

- Hyper-V VM provisioning from the topology (PowerShell) and Ubuntu Autoinstall.
- Multi-VM local topologies with Ansible over SSH.
- DNS behaviour behind VPN clients on the host was not investigated; the lab uses public resolvers.
