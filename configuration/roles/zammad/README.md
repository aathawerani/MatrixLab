# Zammad role

Runs Zammad (support desk) as a self-contained Compose project: the Zammad image in its five
roles (init, web server, scheduler, websocket, nginx), PostgreSQL, Redis, memcached and,
unless `app_settings.zammad.search` is false, a single-node Elasticsearch that only Zammad's
own containers can reach. It follows Zammad's own Compose files, without their backup service.

Only this self-contained form (`app_settings.zammad.database: bundled`) is described; it is
meant for single-machine labs. Versions come from `applications/catalog.yml`, where each of
the five images is pinned by tag and by the digest observed on the lab.

| Setting (`app_settings.zammad`) | Meaning |
|---|---|
| `fqdn` | The name and port people use, e.g. `10.250.10.11:8087`. Zammad builds its links from it. |
| `search`, `search_heap` | Elasticsearch on or off, and its Java heap (default `1g`). |
| `listen_private` | Publish on the private address as well as on loopback. |
| `bootstrap.generate_secrets` | Generate the database password on the machine (`/etc/matrix-platform/zammad-db-password`). |

The role does not create the first administrator: until one exists, Zammad shows its setup
wizard to whoever opens it. On a lab network that is acceptable for the minutes in between.
