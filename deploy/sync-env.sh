#!/usr/bin/env bash
# Run manually from your own computer. This replaces the server's environment file.
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$PROJECT_ROOT/.env"
PYTHON="$PROJECT_ROOT/.venv/bin/python"

[[ -s "$ENV_FILE" ]] || { echo 'The local .env is missing or empty.' >&2; exit 1; }
[[ -x "$PYTHON" ]] || { echo 'Create the project .venv and install requirements first.' >&2; exit 1; }
umask 077
work_dir=$(mktemp -d "${TMPDIR:-/tmp}/personal-chatbot-sync.XXXXXXXX")
trap 'rm -rf "$work_dir"' EXIT
"$PYTHON" "$PROJECT_ROOT/deploy/env_file.py" config "$ENV_FILE" > "$work_dir/config"
{
  IFS= read -r EC2_HOST
  IFS= read -r EC2_USER
  IFS= read -r SSH_KEY
  IFS= read -r SERVER_HOST_KEY_SHA256
} < "$work_dir/config"
[[ -r "$SSH_KEY" ]] || { echo 'The EC2 SSH private key is missing or unreadable.' >&2; exit 1; }
[[ "$EC2_HOST" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]] || { echo 'Invalid EC2 host.' >&2; exit 1; }
[[ "$EC2_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo 'Invalid EC2 user.' >&2; exit 1; }

known_hosts="$work_dir/known_hosts"
ssh-keyscan -T 10 -t ed25519 "$EC2_HOST" > "$known_hosts" 2>/dev/null || { echo 'Could not retrieve the server host key.' >&2; exit 1; }
fingerprint=$(ssh-keygen -lf "$known_hosts" | awk 'NR == 1 {print $2}')
[[ "$fingerprint" == "$SERVER_HOST_KEY_SHA256" ]] || { echo 'Server host key does not match; refusing to upload .env.' >&2; exit 1; }

read -r -p "Replace /etc/personal-chatbot.env on $EC2_HOST and restart the service? [y/N] " answer
[[ "$answer" == y || "$answer" == Y ]] || { echo 'Cancelled.'; exit 0; }

remote_script=$(cat <<'REMOTE'
set -Eeuo pipefail
umask 077
target=/etc/personal-chatbot.env
new=$(mktemp /etc/.personal-chatbot-env.new.XXXXXXXX)
backup=''
switched=0
cleanup() {
  status=$?
  if (( status != 0 && switched )); then
    echo 'Environment update failed; restoring previous configuration.' >&2
    if [[ -n "$backup" && -f "$backup" ]]; then
      mv -f "$backup" "$target"
      systemctl restart personal-chatbot.service || true
    else
      rm -f "$target"
      systemctl stop personal-chatbot.service || true
    fi
  fi
  rm -f "$new"
  [[ -z "$backup" ]] || rm -f "$backup"
}
trap cleanup EXIT
cat > "$new"
[[ -s "$new" ]] || { echo 'Received an empty environment file.' >&2; exit 1; }
chmod 600 "$new"
chown root:root "$new"
if [[ -f "$target" ]]; then
  backup=$(mktemp /etc/.personal-chatbot-env.backup.XXXXXXXX)
  cp -p "$target" "$backup"
fi
mv -f "$new" "$target"
switched=1
systemctl restart personal-chatbot.service
healthy=0
for attempt in $(seq 1 20); do
  if curl -fsS --max-time 2 http://127.0.0.1:8000/health >/dev/null 2>&1; then healthy=1; break; fi
  sleep 2
done
[[ "$healthy" == 1 ]] || { echo 'Health check failed.' >&2; exit 1; }
echo 'Environment updated and service is healthy.'
REMOTE
)
"$PYTHON" "$PROJECT_ROOT/deploy/env_file.py" server "$ENV_FILE" "$work_dir/server.env"
printf -v quoted_script '%q' "$remote_script"
ssh -T -i "$SSH_KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile="$known_hosts" -o ConnectTimeout=15 \
  "$EC2_USER@$EC2_HOST" "sudo -n bash -c $quoted_script" < "$work_dir/server.env"
