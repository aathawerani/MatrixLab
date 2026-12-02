# Nextcloud role

Deploys the observed Nextcloud Apache image and cron sidecar with external PostgreSQL and a private Redis service. It creates fresh host directories and a named Redis data volume; it does not copy, migrate, restore, or back up existing Nextcloud files or database contents.

Provide `matrix_nextcloud_runtime_env` through Ansible Vault or an approved external secret provider. It must include first-install administrator credentials and the PostgreSQL password. Database host, port, name, user and Redis endpoint are generated from topology and override corresponding values in the supplied dictionary. Nextcloud and Redis images are pinned to the observed registry digests emitted by the topology renderer.

Docker Engine and the Compose plugin must already be installed. The application port is bound only to generated loopback/private addresses; Redis is not published on the host. This is a clean-install role, not a migration or upgrade workflow.

## Single-machine labs

`app_settings.nextcloud.database: bundled` adds a PostgreSQL container to the Compose project
instead of using the shared PostgreSQL role. `bootstrap.generate_secrets: true` generates the
administrator and database passwords on the machine and keeps them in root-only files under
`/etc/matrix-platform`, so no vault is needed. `apps: [groupfolders]` installs and enables the
named apps after the first install. `listen_private: true` publishes the port on the private
address as well as on loopback. These are for disposable environments; a shared environment
supplies its secrets through a vault and uses the PostgreSQL role.
