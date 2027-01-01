# Installing a machine's applications from the machine itself

The usual way runs Ansible on a control machine that reaches every node over SSH. Where no
such machine exists, or a node must stay apart from the others (a support desk that customers
reach), the same playbook can be run on the node itself. Nothing else changes: the topology
says what belongs on the node, the catalog says which versions, and the roles do the work.

Everything below is typed on the node.

## 1. The repository and Ansible

```bash
sudo apt-get update && sudo apt-get install -y ansible python3-yaml git
git clone https://github.com/<owner>/MatrixLab ~/matrixlab
cd ~/matrixlab && git checkout <commit being rolled out>
```

Ubuntu's `ansible` package brings the `community.postgresql` collection the playbook names.
With `ansible-core` alone, add it: `ansible-galaxy collection install -r configuration/requirements.yml`.

## 2. Render the environment

```bash
cd ~/matrixlab
MATRIX_PUBLIC_DOMAIN=example.com MATRIX_GCP_PROJECT=my-project \
  python3 scripts/render_environment.py environments/gcp/reference
```

The real domain and project exist only in `generated/`, which Git ignores.

## 3. Preview

```bash
cd ~/matrixlab/configuration
ansible-playbook -i ../generated/gcp/reference/inventory.yml playbooks/preview.yml \
  --limit "$(hostname -s)" --connection local
cat ../generated/gcp/reference/preview/$(hostname -s)/resolved.yml
```

The preview writes files under `generated/` and changes nothing on the machine. `--limit`
keeps the run to this node: plays for applications placed elsewhere find no host and are
skipped. `--connection local` runs the tasks here instead of over SSH.

## 4. Apply

```bash
cd ~/matrixlab/configuration
sudo ansible-playbook -i ../generated/gcp/reference/inventory.yml playbooks/site.yml \
  --limit "$(hostname -s)" --connection local -e matrix_allow_changes=true
```

For a node that needs Docker this runs three things: the base role (packages, the kernel
settings the node's applications need), the Docker role (the pinned packages, then held), and
the role of each application placed on the node.

## If Docker was installed by hand first

The Docker role installs exact versions and does not downgrade. A hand installation that
named only some packages takes the newest of the others, and the role then stops at
"Install pinned Docker packages". Put the machine on the catalog's versions first
(`host_packages.docker` in `applications/catalog.yml`):

```bash
sudo apt-get install -y --allow-downgrades containerd.io=<version> docker-buildx-plugin=<version> docker-ce-rootless-extras=<version>
```

and remove a package source written by hand (`/etc/apt/sources.list.d/docker.sources`), since
the role writes its own (`docker.list`) and apt warns about a source named twice.
