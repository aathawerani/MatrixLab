# GCP environment facts (AliTech reference environment)

Recorded facts about the existing, hand-built GCP environment. The reference topology
(`environments/gcp/reference/topology.yml`) is `managed_by_opentofu: false`; nothing in this
repository changes these VMs unless Ansible is run explicitly with `-e matrix_allow_changes=true`.

Recorded from read-only inventory of the running VMs and the changes made since.

## Naming conventions in this repository

- `alitech.example` stands in for the real public domain. The real domain is configured at
  deployment time and is not committed.
- `example-gcp-project` stands in for the real GCP project ID. Set `MATRIX_GCP_PROJECT` when
  rendering so the generated Ansible inventory uses the real project.
- Roles use `/srv/alitech` as the base directory for services, data and secrets. The existing
  hand-built VMs use a different base directory under `/srv`. Before any role is run against
  them, override the role path defaults (for example `matrix_openproject_root`) in a local,
  uncommitted variables file; otherwise the roles would create a second, empty deployment
  alongside the existing one.

## Project and network

| Item | Value |
|---|---|
| Project | `example-gcp-project` (placeholder; the real project ID is not committed) |
| Region / zone | `us-central1` / `us-central1-b` |
| VPC / subnet | `matrix-dev-vpc` / `matrix-dev-subnet` |
| Administration | SSH through Google IAP only; no public SSH |

## VMs

| VM | Hostname | Private IP (reserved) | Machine type | vCPU / RAM | Boot disk |
|---|---|---|---|---|---|
| VM01 | `matrix-dev-vm-01` | 10.20.0.2 | `n4-standard-4` | 4 / ~15 GiB | 200 GB |
| VM02 | `matrix-dev-vm-02` | 10.20.0.3 | `n4-standard-4` | 4 / ~15 GiB | 200 GB |
| VM03 | `matrix-dev-vm-03` | 10.20.0.4 | `n4-standard-4` | 4 / ~15 GiB | 300 GB |

All run Ubuntu 24.04.5 LTS. The VMs run on a scheduled start/stop policy and are off outside
working hours. On every boot Docker,
Caddy, Mattermost and PostgreSQL start automatically and containers with restart policy
`unless-stopped` come back.

Note: `environments/sizing.yml` maps logical sizes to `e2-*` machine types for new
OpenTofu-managed GCP environments. That mapping is provisional and does not describe the
reference VMs, which are `n4-standard-4`.

## Installed software (observed)

| VM | Software |
|---|---|
| VM01 | GitLab CE `19.5.3-ce.0` (bundled Redis, external PostgreSQL on VM02); Docker Engine 29.9.3 installed (no containers) |
| VM02 | PostgreSQL 17.11; GitLab Runner 19.5.3 (installed, not registered); Docker Engine 29.9.3; Docker Compose v5.7.0; container `gitlab-redis` (`redis:7.2-alpine`, consumer unverified) |
| VM03 | Docker Engine 29.9.3; Docker Compose v5.7.0; PostgreSQL client 17.11; Caddy 2.11.9; OpenProject; Nextcloud 35.0.2; SonarQube 26.11; Mattermost 12.0.2 |

Docker Engine and Compose are installed by hand. No role in this repository installs them yet;
the OpenProject, Nextcloud and SonarQube roles assume they are present.

## Firewall paths

| Source | Destination | Port | Purpose | Status |
|---|---|---|---|---|
| Internet | VM03 | TCP 80, 443 | Caddy public sites, Let's Encrypt HTTP-01 | open (verified 23 Nov 2026) |
| VM01 | VM02 | TCP 5432 | GitLab database | applied |
| VM03 | VM02 | TCP 5432 | Application databases | applied |
| VM02 | VM01 | TCP 443 | GitLab Runner → GitLab (HTTPS) | open and in use (Runner registered 24 Nov 2026) |
| VM02 | VM01 | TCP 80 | — | blocked; not needed (GitLab no longer listens on 80) |

VM01 and VM02 have no external IP. VM03 has one (not recorded here).

## Public exposure (live since 23 November 2026)

| Public hostname | Application | Upstream on VM03 |
|---|---|---|
| `projects.<domain>` | OpenProject | `127.0.0.1:8080` |
| `cloud.<domain>` | Nextcloud | `127.0.0.1:8081` |
| `chat.<domain>` | Mattermost | `127.0.0.1:8065` |
| `support.<domain>` | Zammad on a machine of its own (VM06), which has its own public address; not served by Caddy on VM03. See "Support desk on its own machine" below | — |
| `demo.<domain>` | demos under path prefixes; DNS record requested, not configured | — |

Caddy binds `10.20.0.4:80/443` and uses Let's Encrypt. The former internal
`*.matrix-dev.internal` Caddy sites were removed. Application settings changed for the public
names: OpenProject `OPENPROJECT_HOST__NAME` and `COLLABORATIVE_SERVER_URL`; Nextcloud
`trusted_domains`, `overwritehost`, `overwrite.cli.url`, `default_phone_region`,
`maintenance_window_start=12` (UTC), `serverid`; Mattermost `SiteURL`. See
`security-baseline.md` and `runbooks/expose-application.md`.

Configuration backups were kept next to each file with a `before-*` suffix
(`/etc/caddy/Caddyfile.before-public-*`, OpenProject `.env.before-public`, Mattermost
`config.before-public.json`, OpenProject `docker-compose.override.yml.before-autoheal-removal`).

## GitLab HTTPS and Runner (24 November 2026)

GitLab serves `https://gitlab.matrix-dev.internal` on `127.0.0.1:443` and `10.20.0.2:443` with a
certificate from a private, name-constrained CA on VM01 (an earlier decision the same day to stay
on HTTP was reversed because VM02 → VM01 TCP 80 is blocked while 443 is open). The Runner on VM02
is registered with the Docker executor (`alpine:3.21`, 2 CPUs, 4 GB, one job at a time) and
trusts the CA. Administrators reach GitLab through `scripts/client/gitlab-tunnel.zsh`.
See `runbooks/gitlab-private-https.md`.

## GitLab structure and operating policy (25 November and 2 December 2026)

- 25 November: IT chose Identity-Aware Proxy over a VPN for developer access (ports 22 and 443
  to VM01 only; developers get no shell on any VM). A sandbox group `dev` with the projects
  `demos` and `pocs` and one administrator-owned user account were created by hand. Access for
  developers is not open yet.
- 2 December: the operating policy was applied from a private platform file started from
  `gitlab/platform.starter.yml`, following `runbooks/gitlab-operating-policy-rollout.md`. The
  existing `dev` group was adopted, not recreated; its two projects were not touched. Result:
  groups `teams` (six teams), `products`, `customers`, `platform`; projects
  `platform/platform-config` (holds the private file and the inventory) and `platform/ci-policy`
  (the generated policy pipeline). No products, customers or accounts were created.
- The Runner on VM02 gained `extra_hosts` for GitLab's name, and `gitlab/runner_check.py`
  passed: its jobs can pull the policy image, install PyYAML and reach GitLab's API.
- OpenTofu is installed on VM01; its state is in `/var/lib/matrix-platform`. The tools'
  administrator token is in `/etc/gitlab/matrix-admin-token` (90 days). The private file is
  `/etc/matrix-platform/platform.yml`. A GitLab backup and a configuration backup were taken
  before the apply.

Also observed: Docker Engine is installed on VM01 but unused; GitLab's NGINX status page listens
on `0.0.0.0:8060` (VM01 has no external IP; restrict to `127.0.0.1` when GitLab is managed by the
role).

## Documents structure and release publishing (4 and 7 December 2026)

- 4 December: the documents structure was applied on VM03 with `nextcloud/configure.py` from a
  private platform file started from `gitlab/platform.starter.yml`: the Team folder
  `Engineering` with its eight areas, the groups named after the GitLab teams, a Readme in each
  area, the templates and the GitLab manual in `Handbook`. No example accounts, products or
  customers. The Team folders app was installed for this; a database backup was taken first.
- The account `gitlab-publisher` exists for release pipelines only. Its app password is in
  `/etc/matrix-platform/nextcloud-publisher-token` (root only) on VM03 and on VM01.
- 4 December: GitLab received the publishing variables (protected, on the `products` and
  `customers` groups) and the central pipeline gained the `publish-documents` job. Nothing has
  been published yet: there is no product, so the first version tag is the first real test.
- 7 December: the first apply printed the app password, because the value was not marked
  sensitive. The password was replaced the same way `nextcloud/README.md` describes (account
  removed and recreated), the code was corrected so previews and applies show
  `(sensitive value)`, and the saved apply output was deleted. Applies are no longer saved to
  `/tmp`.
- Existing GitLab accounts kept their own limits (they may still create personal projects and
  groups); the instance defaults apply to accounts created from now on.

## Chat structure and release announcements (8 December 2026)

- Mattermost on VM03 was converted from the packaged commercial build (which runs as the free
  "Entry" edition and hides history beyond 10,000 messages) to the open-source Team Edition of
  the same version, 12.0.2, following `documentation/runbooks/mattermost-team-edition.md`.
  A database dump was taken on VM02 first. The previous program folder is kept beside the new
  one until the server has been in use for a while. The rollback in the runbook was exercised
  once and took seconds. The package stays registered and held; it is not upgraded with `apt`.
- Consequences of the edition, accepted: two-factor authentication cannot be forced (the
  structure tool names who has not switched it on), no single sign-on, no read-only channels,
  phone notifications through Mattermost's free test service. Local mode is on, so the
  structure tool administers the server from VM03 without a password.
- The chat structure was applied with `mattermost/configure.py` from the private platform
  file: the existing team was used as it is, and received `announcements`, `releases`,
  `support` and the private `platform` channel, plus one posting address for `releases`.
  No example people, products or customers. The tools work through the account
  `matrix-tools`; its password and the posting addresses are root-only files on VM03.
- Administration and daily use are separate accounts, as in GitLab. Mattermost allows one
  account per email address, so the administration account uses a plus-address.
- GitLab received the posting-address file (root only, on VM01) and the central pipeline gained
  the `announce-release` job. Nothing is announced yet: there is no product. The connections
  from repositories to channels appear when the first product is added to the platform file.

## Planning structure and the link from GitLab (9 December 2026)

- OpenProject 17.9.6 (Community) on VM03 got its structure from `openproject/configure.py`:
  a group per team, the empty projects `Products` and `Customers`, the GitLab tab in every new
  project and visible to every role, and two-factor authentication required for everybody.
  Self-registration was off already. Backup taken first on VM02
  (`/var/backups/openproject-before-structure-2026-12-09.dump`).
- On this VM the tool reaches OpenProject by its public name (`planning.url`): OpenProject
  sits behind its own proxy and refuses plain requests on the local port.
- A team `project-managers`, marked `gitlab: false`, exists in the documents, chat and
  planning and has no place in GitLab. It is empty until real people are named.
- Accounts: `admin` (built in), `matrix-tools` (the tool's administrator; only its access
  token is kept, in a root-only file), `gitlab-link` (reads and comments; GitLab reports merge
  requests with it) and one personal account, placed in its teams by the tool.
- The access token of `gitlab-link` was carried once, encrypted, to VM01
  (`/etc/matrix-platform/openproject-gitlab-token`). GitLab has no product or customer
  repository yet, so no webhook exists yet: each repository gets one in the apply that
  creates it. The token travels in a request header GitLab does not show again.
- Left to do by hand: delete OpenProject's two demo projects (they are public), give `admin`
  a real email address.

## Pending updates (held, 24 November 2026)

| Package | Installed | Available | Plan |
|---|---|---|---|
| GitLab CE / Runner | 19.5.3 | 19.6.1 / 19.6.0 | upgrade together, planned |
| PostgreSQL server and client | 17.11 | 17.12 | planned minor upgrade (restarts the database) |
| Mattermost | 12.0.2 | 12.1.0 | planned |
| Docker Engine / Compose | 29.9.3 / 5.7.0 | 29.10.0 / 5.8.0 | planned (restarts all containers) |

## Open items

1. Developer access to GitLab (WireGuard on VM03 or IAP; pending network approval). See `developer-access.md`.
2. Developer accounts, group, protected branches and merge-request rules.
3. GitLab → Mattermost notifications; optional AI review (PR-Agent with Claude API).
4. Planned upgrades: GitLab and Runner 19.6, PostgreSQL 17.12, Mattermost 12.1, Docker 29.10.
5. `demo.<domain>`: DNS record, then Caddy path routes (renderer support not yet implemented).
6. Outgoing email (SMTP) for all applications; password-reset emails do not work today.
7. SonarQube placement (stays on VM03 until capacity is measured).
8. Apply package holds and the security baseline through Ansible; restrict GitLab's status page.

## Support desk on its own machine (1 January 2027)

Customers reach the support desk, so it does not share a machine or a network path with the
code and the databases. `environments/gcp/reference/topology.yml` places `zammad` alone on
VM06 (`e2-standard-4`, 100 GB, Ubuntu 24.04) with its own PostgreSQL, Redis, memcached and
Elasticsearch. It is published on the machine itself only (`127.0.0.1:8087`).

- VM06 cannot reach GitLab, PostgreSQL or SSH on the other machines (checked from VM06). It
  reaches VM03 on 443 only, the same port the internet reaches.
- No machine reaches VM06 except through Identity-Aware Proxy on 22.
- The installation is run on VM06 itself (`runbooks/install-on-the-machine-itself.md`), since
  no control machine reaches it.
- Not done yet: the public entry on VM06 (this repository describes one proxy per
  environment, on VM03), email, and a backup of the support desk's own database.
