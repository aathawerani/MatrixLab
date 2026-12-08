# Runbook: converting a packaged Mattermost to the open-source Team Edition

From version 11, Mattermost's Debian package is the commercial build. Without a licence it runs
as the free "Entry" edition, which hides message history beyond 10,000 messages (server-wide).
The open-source Team Edition has no such cap. It lacks single sign-on, enforced two-factor
authentication, guest accounts and read-only channels; see `mattermost/README.md` for how the
platform lives with that.

This converts an installation made by `configuration/roles/mattermost` (package, native systemd
service, external PostgreSQL) to Team Edition **of the same version**, keeping configuration,
data and database. Mattermost is down for a few minutes. Do it before people depend on the
server; do not combine it with a version upgrade.

Every step names the machine. Nothing here prints a password or the database connection line.

## Before

| Check | Command (chat machine) |
|---|---|
| Installed version and that the package is held | `dpkg -l 'mattermost*' \| grep '^[hi]i'; apt-mark showhold \| grep -i matter` |
| Which build runs (`true` = commercial) | `curl -s 'http://127.0.0.1:8065/api/v4/config/client?format=old' \| python3 -c 'import sys,json; c=json.load(sys.stdin); print(c["Version"], c["BuildEnterpriseReady"])'` |
| Database name and host, without the password | `sudo python3 -c 'import json,urllib.parse as u; p=u.urlparse(json.load(open("/opt/mattermost/config/config.json"))["SqlSettings"]["DataSource"]); print("database:", p.path.lstrip("/"), "host:", p.hostname, "user:", p.username)'` |

Go only if the version to install equals the version installed.

## 1. Fetch and inspect Team Edition (changes nothing)

```bash
V=<version>; cd ~ && curl -fsSLO https://releases.mattermost.com/$V/mattermost-team-$V-linux-amd64.tar.gz \
  && sha256sum mattermost-team-$V-linux-amd64.tar.gz \
  && rm -rf ~/mm-team && mkdir ~/mm-team && tar -xzf mattermost-team-$V-linux-amd64.tar.gz -C ~/mm-team \
  && ls ~/mm-team/mattermost | grep -i licen
```

Team Edition carries `MIT-COMPILED-LICENSE.md`; the commercial build carries
`ENTERPRISE-EDITION-LICENSE.txt`. Compare the checksum with the one Mattermost publishes for
that version.

## 2. Back up

Database machine:

```bash
sudo -u postgres pg_dump -Fc <database> | sudo tee /var/backups/mattermost-before-team-edition-$(date +%F).dump >/dev/null \
  && sudo chmod 600 /var/backups/mattermost-before-team-edition-*.dump && sudo ls -l /var/backups/mattermost-before-team-edition-*.dump
```

The program folder is kept whole in step 3 (it is moved, not deleted).

## 3. Convert (Mattermost is down from the first command to the last)

Chat machine:

```bash
V=<version>
sudo systemctl stop mattermost
sudo mv /opt/mattermost /opt/mattermost.entry-$V
sudo cp -a ~/mm-team/mattermost /opt/mattermost
sudo cp -a /opt/mattermost.entry-$V/config/config.json /opt/mattermost/config/config.json
for d in data plugins client/plugins; do [ -d /opt/mattermost.entry-$V/$d ] && sudo cp -a /opt/mattermost.entry-$V/$d/. /opt/mattermost/$d/ ; done
sudo chown -R mattermost:mattermost /opt/mattermost
sudo systemctl start mattermost
```

`mkdir -p` the three folders first if the tarball does not ship them. To let the structure tool
create its administrator account without a password, switch local mode on while the service is
stopped (`ServiceSettings.EnableLocalMode: true` in `config.json`) and set
`chat.run: [sudo, -u, mattermost]` in the platform file.

## 4. Verify

```bash
for i in $(seq 30); do curl -fsS http://127.0.0.1:8065/api/v4/system/ping >/dev/null 2>&1 && break; sleep 5; done
curl -s 'http://127.0.0.1:8065/api/v4/config/client?format=old' | python3 -c 'import sys,json; c=json.load(sys.stdin); print(c["Version"], c["BuildEnterpriseReady"])'
sudo journalctl -u mattermost --since -5min --no-pager | grep -ciE '"level":"(error|fatal)"'
```

Expect the same version and `false`. Sign in through the public name, check an existing channel.

The package stays registered and held: `apt` will not replace the files. Keep the hold. A later
upgrade is this runbook again with the new Team Edition archive, not `apt upgrade`.

## Rollback

```bash
V=<version>
sudo systemctl stop mattermost
sudo mv /opt/mattermost /opt/mattermost.team-$V && sudo mv /opt/mattermost.entry-$V /opt/mattermost
sudo systemctl start mattermost
```

Both builds of one version use the same database layout, so the database is not restored for a
rollback. The dump from step 2 is for the case that something else went wrong.

## After

Apply the structure (`mattermost/configure.py`), then remove `~/mm-team`, the archive, and,
once the server has been in use for a while, `/opt/mattermost.entry-<version>`.
