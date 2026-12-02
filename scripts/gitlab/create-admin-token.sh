#!/usr/bin/env bash
# Create the administrator API token the platform tools use, on a GitLab that already runs.
# (On a machine built by this repository's Ansible role, the role does this itself.)
#
#   sudo bash scripts/gitlab/create-admin-token.sh [token file] [days valid]
#
# Run on the GitLab server. Creates a personal access token named "matrix-platform" for the
# root user (scope: api), stores it in a root-only file (default /etc/gitlab/matrix-admin-token)
# and checks that GitLab accepts it. The token is never printed. If the file already exists,
# nothing is changed; to replace the token, delete the file and run this again (the old
# token of that name is revoked).
set -euo pipefail
file=${1:-/etc/gitlab/matrix-admin-token}
days=${2:-90}

[ "$(id -u)" = 0 ] || { echo "Run with sudo." >&2; exit 1; }
command -v gitlab-rails >/dev/null || { echo "gitlab-rails not found: run this on the GitLab server." >&2; exit 1; }
if [ -s "$file" ]; then
  echo "$file already exists; nothing changed. Delete it first to replace the token."
  exit 0
fi

umask 077
token="matrix-$(openssl rand -hex 24)"
echo "== Creating the token (GitLab takes about a minute to start its console)"
printf '%s' "$token" | MATRIX_TOKEN_DAYS="$days" gitlab-rails runner '
  value = $stdin.read
  user = User.find_by_username("root")
  user.personal_access_tokens.where(name: "matrix-platform", revoked: false).find_each(&:revoke!)
  pat = user.personal_access_tokens.build(scopes: ["api"], name: "matrix-platform",
                                          expires_at: ENV.fetch("MATRIX_TOKEN_DAYS").to_i.days.from_now)
  if pat.respond_to?(:organization) && pat.organization.nil? && user.respond_to?(:organization)
    pat.organization = user.organization
  end
  pat.set_token(value)
  pat.save!
'
printf '%s\n' "$token" > "$file"
chmod 600 "$file"

# Check it, without putting the token on a command line.
url=$(awk -F"['\"]" '/^external_url/ {print $2; exit}' /etc/gitlab/gitlab.rb)
ca=${MATRIX_CA_FILE:-/etc/gitlab/trusted-certs/matrix-dev-private-ca.crt}
trust=()
[ -f "$ca" ] && trust=(--cacert "$ca")
code=$(curl -s -o /dev/null -w '%{http_code}' "${trust[@]}" -H @<(printf 'PRIVATE-TOKEN: %s' "$token") \
  "$url/api/v4/application/settings" || true)
if [ "$code" = 200 ]; then
  echo "== Token stored in $file (root only), valid $days days, accepted by $url"
else
  echo "== Token stored in $file, but $url answered HTTP ${code:-none} when it was tried." >&2
  exit 1
fi
