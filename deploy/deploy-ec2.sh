#!/usr/bin/env bash
# Runs as chatdeploy on Amazon Linux 2023, invoked by GitHub Actions over SSH.
set -Eeuo pipefail
umask 077
release_id="${1:?Missing release ID}"
[[ "$release_id" =~ ^[a-f0-9]{40}-[0-9]+-[0-9]+$ ]] || { echo 'Invalid release ID'; exit 1; }
root=/opt/personal-chatbot
archive="$root/incoming/$release_id.tar.gz"
release="$root/releases/$release_id"
current="$root/current"
[[ -f "$archive" ]] || { echo 'Release archive is missing'; exit 1; }
[[ ! -e "$release" ]] || { echo 'Release already exists'; exit 1; }
command -v python3.12 >/dev/null || { echo 'python3.12 is required'; exit 1; }
mkdir -p "$root/releases" "$release"
tar -xzf "$archive" -C "$release" --no-same-owner
python3.12 -m venv "$release/.venv"
"$release/.venv/bin/python" -m pip install -r "$release/requirements.txt"
(cd "$release" && "$release/.venv/bin/python" -c 'from chat.main import app; assert app is not None')

previous=''
if [[ -L "$current" ]]; then previous=$(readlink -f "$current"); fi
if [[ -e "$current" && ! -L "$current" ]]; then echo 'Current path must be a symlink'; exit 1; fi
switched=0
rollback() {
  status=$?
  if (( status != 0 && switched )); then
    echo 'Deployment failed after switching; restoring previous release.' >&2
    if [[ -n "$previous" && -d "$previous" ]]; then
      ln -s "$previous" "$root/.rollback-$release_id"
      mv -Tf "$root/.rollback-$release_id" "$current"
      sudo -n /usr/bin/systemctl restart personal-chatbot.service || true
    else
      rm -f "$current"
      sudo -n /usr/bin/systemctl stop personal-chatbot.service || true
    fi
  fi
}
trap rollback EXIT
ln -s "$release" "$root/.next-$release_id"
mv -Tf "$root/.next-$release_id" "$current"
switched=1
sudo -n /usr/bin/systemctl restart personal-chatbot.service
healthy=0
for attempt in $(seq 1 20); do
  if curl -fsS --max-time 2 http://127.0.0.1:8000/health >/dev/null; then healthy=1; break; fi
  sleep 2
done
[[ "$healthy" == 1 ]] || { echo 'Health check failed' >&2; exit 1; }
rm -f "$archive"
echo "Deployed release $release_id successfully."
