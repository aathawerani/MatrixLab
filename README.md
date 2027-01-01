# MatrixLab

Two things live in this repository, and they can be used separately.

**Layer 1, the environment.** Configuration-as-code for rebuilding the same application
environment on GCP, AWS or Azure, **with the VM layout set in configuration**: which VMs
exist, which application runs on which, and how they reach each other. Application data is out
of scope (no backups or migration).

**Layer 2, the engineering platform.** One *platform file* describes an organisation (teams,
products, customers, who may see which customer), and five small tools turn it into the real
configuration of GitLab, Nextcloud, Mattermost, OpenProject and Zammad, so a team or a
customer has one name and one set of access rules everywhere. Each tool has a `plan` and an
`apply`, never deletes anything, and comes with a simulation that signs in as example people
and proves the rules. Start with [`gitlab/platform.example.yml`](gitlab/platform.example.yml)
and the READMEs listed under "Further documentation".

Layer 2 does not need Layer 1: the tools work against any installation of those five
applications, on premises or in a cloud. So far it runs on a Hyper-V lab and on an environment
in GCP, where it was applied to applications installed by hand.

## Why this exists

MatrixLab started as the groundwork for a development environment in which AI agents and
people work side by side:

- **The same guardrails for AI and human developers.** A merge request is checked and gated
  the same way whoever wrote it, and an AI agent's approval never counts as a review.
- **Review and testing shared between AI and people,** rather than piled onto either.
- **Fewer silos.** Departments tend to work in their own tools. When source code, documents,
  chat, planning and support share one set of names and are linked to each other, a hand-over
  between teams is visible instead of being a place where things get lost.
- **Knowledge that belongs to the organisation,** in a form both people and AI can use.
- **Less time on small things,** so that both can work on the real problems.

The requirement behind Layer 1 was that the whole environment can be set up again by changing
a few easy configuration settings, not by rewriting scripts.

This is a project that keeps moving. What worked and what did not is recorded as it happens,
and the status tables below say what has been proven and what has not.

## What is next

- Developers start using the four applications on the real environment.
- CI/CD pipelines for building and delivering the products.
- Automation between the applications (n8n).
- AI code review as part of the merge request flow.
- Email for the support desk (done on the lab, 12 Dec 2026).

What was decided and is not built yet, item by item, with what exists today in its place:
[`documentation/backlog.md`](documentation/backlog.md).

- A full run from an empty machine through every simulation at each major milestone. The first
  was on 12 Dec 2026 (see "Status").

Not planned: single sign-on. Each application keeps its own accounts, with two-factor
authentication, and the platform file keeps them in step.

## Layer 1: the environment

- OpenTofu provisions the cloud infrastructure.
- Ansible configures the OS and the applications (one role per application).
- Docker Compose runs the containerised apps; Ansible roles manage the GitLab Omnibus and Mattermost packages.
- One topology file per environment decides how many VMs exist and which apps run on each.
  See [`documentation/topology-model.md`](documentation/topology-model.md).

## Layout

```text
applications/catalog.yml                   what each app needs (versions, ports, deps, DBs, exposure)
environments/sizing.yml                    logical size -> machine type per cloud
environments/<provider>/<env>/topology.yml which VMs exist and which apps run on each
scripts/render_environment.py              validate + resolve -> generated/<provider>/<env>/
infrastructure/opentofu/modules/topology-input   provider-free spec reader (guards included)
infrastructure/opentofu/providers/{gcp,aws,azure}  cloud stacks driven by the spec
configuration/playbooks/site.yml           real deployment (plays target app groups)
configuration/playbooks/preview.yml        renders every host's config locally — no SSH, no changes
configuration/roles/                       one role per application
tests/                                     tests of both layers (stand-in servers for the five tools)

gitlab/                                    Layer 2: the platform file, GitLab's configuration (OpenTofu), policy pipeline, simulation
nextcloud/ mattermost/ openproject/ zammad/  Layer 2: one structure tool and one simulation per application
scripts/lab/                               builds the Hyper-V lab and proves both layers on it
```

## Change the layout

Edit `nodes:` in a topology file. For example, to give SonarQube its own VM:

```yaml
  vm03: {hostname: ..., private_ip: 10.30.0.12, size: large, applications: [caddy, openproject, nextcloud, mattermost]}
  vm04: {hostname: ..., private_ip: 10.30.0.13, size: medium, applications: [sonarqube]}
```

Then, from the repository root on your control machine:

```bash
python3 scripts/render_environment.py environments/gcp/development   # validate + generate
MATRIX_PUBLIC_DOMAIN=example.com MATRIX_GCP_PROJECT=my-project python3 scripts/render_environment.py environments/gcp/reference  # real domain and project
cat generated/gcp/development/placement.md generated/gcp/development/connectivity.md

cd configuration
ansible-playbook -i ../generated/gcp/development/inventory.yml playbooks/preview.yml   # safe, local only
```

For an OpenTofu-managed environment (never the GCP reference environment):

```bash
tofu -chdir=infrastructure/opentofu/providers/gcp init
tofu -chdir=infrastructure/opentofu/providers/gcp workspace select -or-create gcp-development
tofu -chdir=infrastructure/opentofu/providers/gcp plan -var spec_file=$PWD/generated/gcp/development/tofu-input.json
```

`site.yml` refuses to change any host unless you run it with `-e matrix_allow_changes=true`.

## Status

### Layer 1: the environment

| Part | State |
|---|---|
| Topology, catalog, renderer, validation | working; 99 of the 477 tests (`python3 -m unittest discover -s tests`) |
| Configuration previews | PostgreSQL, GitLab HTTPS, Runner CA fragment, Caddy, SonarQube, and inventory-derived OpenProject/Nextcloud/Mattermost/Zammad/test mail manifests |
| Ansible roles, run on a VM | On the single-VM lab, by `scripts/lab/build.sh`: `common`, `docker`, `gitlab`, `gitlab_runner`, and the self-contained ("bundled database") forms of `nextcloud`, `mattermost` (Team Edition), `openproject` and `zammad` |
| Ansible roles, not yet run on a VM | `postgresql`, `caddy`, `sonarqube`, and the multi-VM forms of `nextcloud`, `mattermost` (package) and `openproject` that use the shared PostgreSQL. `ansible-playbook --syntax-check` passes for every environment (checked in CI) |
| OpenTofu GCP/AWS/Azure stacks | written and formatted; **not yet `init`/`validate`d against real providers**; no VM has been created by them |
| Admin access (AWS SSM, Azure Bastion), NAT/egress | not yet |
| Real environment (GCP reference) | Three VMs built and installed **by hand** before this repository; the repository describes them (`managed_by_opentofu: false`) and OpenTofu refuses to manage them. Public sites behind Caddy with Let's Encrypt since 23 Nov 2026 and GitLab's private HTTPS and Runner since 24 Nov 2026, both configured by hand |
| Local Hyper-V lab | one VM running all five applications, built by `scripts/lab/build.sh`; see [`documentation/hyperv-local.md`](documentation/hyperv-local.md) |
| Rebuild from nothing | **The lab: yes.** On 12 Dec 2026 `scripts/lab/prove.sh` took a clean Ubuntu VM to all five applications installed, structured, linked and simulated in one unattended run of 53 minutes (build 34, structures 8, simulations 10), 139 of 139 scenarios passing and every tool reporting nothing to change afterwards. Still by hand before it starts: creating the VM and installing Ubuntu. **A cloud environment: no**; the cloud stacks have not been run |

### Layer 2: the engineering platform

| Application | Structure from the platform file | Proven on the lab | On the real environment |
|---|---|---|---|
| GitLab | `gitlab/opentofu` (OpenTofu, GitLab provider) | `gitlab/simulate.py`: access rules, merge request rules and the release story, 46 of 46 (plus 11 specification scenarios, rules held to the roadmap, S1 to S11, passed 14 Dec 2026) | Applied 2 Dec 2026 |
| Nextcloud | `nextcloud/configure.py` | `nextcloud/simulate.py`, 23 of 23 | Applied 4 to 7 Dec 2026 |
| Mattermost | `mattermost/configure.py` | `mattermost/simulate.py`, 16 of 16 | Applied 8 Dec 2026 |
| OpenProject | `openproject/configure.py`; `openproject/roadmap.py` loads a roadmap file, ties tasks and bugs to user stories, and writes the roadmap's index from OpenProject | `openproject/simulate.py`, 30 of 30 (16 Dec 2026, with roles by responsibility); roadmap loaded and re-run with nothing to change, 14 Dec 2026 | Applied 9 Dec 2026 |
| Zammad | `zammad/configure.py` | `zammad/simulate.py`, 38 of 38 (with email) | Not installed there |

All five simulations also pass together on a lab built from nothing in one run (139 scenarios:
GitLab 46, Nextcloud 23, Mattermost 16, OpenProject 21, Zammad 33; 12 Dec 2026).

Links between the applications (release documents and announcements, merge requests on work
packages, ticket notices in chat, a ticket becoming a work package) are proven on the lab. On
the real environment the links are configured but have not carried a real event yet, because
no product has been added there. 378 of the 477 tests cover this layer, each tool against a
stand-in server.

Applied on the lab on 21 Dec 2026 and waiting to be applied on the real environment:

- **Merge requests no longer say whether AI was used.** The `ai_assisted` line and the `ai::`
  labels are gone; every change passes the same checks, and `allowed_paths` holds any merge
  request that lists it (`documentation/gitlab-operating-policy.md`, section 11).
- **A policy page for OpenProject** is placed in the documents: `Policies/Planning and
  tracking work.md` (the two compulsory fields, who may do what, which role gives which
  status). It is what to point people to.
- **Documents that went stale in Nextcloud** are listed by `nextcloud/configure.py`, and
  `--replace "<document>"` takes the repository's text for the ones named (`nextcloud/README.md`).

What is planned and what is still undecided: [`documentation/backlog.md`](documentation/backlog.md).
How a product's roadmap and specifications come in, and what a roadmap file must look like:
[`documentation/runbooks/roadmap-and-specifications.md`](documentation/runbooks/roadmap-and-specifications.md).

`generated/` is git-ignored. Regenerate it whenever the topology changes.

The preview playbook is local-only. OpenProject and Nextcloud deployment roles generate Compose files but require Vault-supplied runtime values; OpenProject additionally requires a Caddy base image pinned by registry digest. Docker Engine/Compose must be preinstalled. Mattermost emits a JSON merge fragment and
must never replace the complete `config.json` (which contains the database DataSource).
GitLab's private HTTPS preview requires a separately provisioned certificate/key, trusted CA,
and private name resolution. The preview does not issue certificates or change DNS.


## Licence

[MIT](LICENSE): use it, change it, build on it; no permission needed. Keep the copyright
notice. It comes with no warranty.

One file is the exception. `configuration/roles/zammad/templates/compose.yaml.j2` follows
Zammad's own Compose files (github.com/zammad/zammad-docker-compose), which are published
under the GNU AGPL v3, and is provided under that licence.

MatrixLab installs and configures other people's software (GitLab, Nextcloud, Mattermost,
OpenProject, Zammad and what they need). Each of those has its own licence; nothing of theirs
is copied into this repository.

## Further documentation

- [GCP environment facts](documentation/gcp-environment.md)
- [DNS and exposure plan](documentation/dns-and-exposure.md)
- [Security baseline](documentation/security-baseline.md)
- [Runbook: expose an application](documentation/runbooks/expose-application.md)
- [Runbook: GitLab private HTTPS and Runner](documentation/runbooks/gitlab-private-https.md)
- [Runbook: applying the GitLab operating policy to a GitLab in use](documentation/runbooks/gitlab-operating-policy-rollout.md)
- [Runbook: writing a product's first roadmap and specifications](documentation/runbooks/starting-a-products-specifications.md)
- [Runbook: writing a product's glossary](documentation/runbooks/product-glossary.md)
- [Runbook: reviewing a specification before it is proposed](documentation/runbooks/reviewing-a-specification.md)
- [Local lab: build and prove everything in one run](documentation/hyperv-local.md)
- [Developer access (design)](documentation/developer-access.md)
- [GitLab operating policy](documentation/gitlab-operating-policy.md) and its [configuration tool](gitlab/README.md)
- [Documents in Nextcloud, from the same file](nextcloud/README.md)
- [Chat in Mattermost, from the same file](mattermost/README.md)
- [Planning in OpenProject, from the same file](openproject/README.md)
- [Support desk in Zammad, from the same file](zammad/README.md)

## Ansible implementation status

See [Stage 3 implementation status](documentation/STAGE3_IMPLEMENTATION.md) for implemented roles, required secret inputs, deployment guards, and remaining work.
