#!/usr/bin/env bash
# GitHub Actions runner: verify the committed public archive and deploy through SSM.
set -Eeuo pipefail
: "${GITHUB_SHA:?}" "${GITHUB_RUN_ID:?}" "${GITHUB_RUN_ATTEMPT:?}" "${RUNNER_TEMP:?}"
: "${EC2_INSTANCE_ID:?}" "${AWS_REGION:?}"
[[ "$GITHUB_SHA" =~ ^[a-f0-9]{40}$ && "$GITHUB_RUN_ID" =~ ^[0-9]+$ && "$GITHUB_RUN_ATTEMPT" =~ ^[0-9]+$ ]] || { echo 'Invalid GitHub release identifier' >&2; exit 1; }
[[ "$EC2_INSTANCE_ID" =~ ^i-[a-f0-9]{8,17}$ ]] || { echo 'Invalid EC2 instance ID' >&2; exit 1; }
release_id="${GITHUB_SHA}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
archive="$RUNNER_TEMP/personal-chatbot-source.tar.gz"
curl -fsSL --retry 3 --max-time 90 "https://codeload.github.com/Cynthia1211/PersonalChatbot/tar.gz/$GITHUB_SHA" -o "$archive"
digest=$(sha256sum "$archive" | awk '{print $1}')
export RELEASE_ID="$release_id" ARCHIVE_SHA256="$digest"
python3 - "$RUNNER_TEMP/ssm-parameters.json" <<'PY'
import json, os, shlex, sys
revision=os.environ['GITHUB_SHA']
release=os.environ['RELEASE_ID']
digest=os.environ['ARCHIVE_SHA256']
script=r'''set -Eeuo pipefail
work=$(mktemp -d /tmp/personal-chatbot-release.XXXXXXXX)
cleanup() { rm -rf -- "$work"; rm -f -- "/opt/personal-chatbot/incoming/RELEASE_ID.sh"; }
trap cleanup EXIT
curl -fsSL --retry 3 --max-time 90 "https://codeload.github.com/Cynthia1211/PersonalChatbot/tar.gz/REVISION" -o "$work/archive.tar.gz"
printf '%s  %s\n' 'DIGEST' "$work/archive.tar.gz" | sha256sum --check --status || { echo 'Archive checksum mismatch' >&2; exit 1; }
mkdir "$work/source"
tar -xzf "$work/archive.tar.gz" -C "$work/source" --strip-components=1
tar -czf "$work/release.tar.gz" -C "$work/source" .
install -o chatdeploy -g chatdeploy -m 600 "$work/release.tar.gz" "/opt/personal-chatbot/incoming/RELEASE_ID.tar.gz"
install -o chatdeploy -g chatdeploy -m 700 "$work/source/deploy/deploy-ec2.sh" "/opt/personal-chatbot/incoming/RELEASE_ID.sh"
runuser -u chatdeploy -- /bin/bash "/opt/personal-chatbot/incoming/RELEASE_ID.sh" RELEASE_ID
'''.replace('REVISION',revision).replace('RELEASE_ID',release).replace('DIGEST',digest)
with open(sys.argv[1], 'w') as f: json.dump({'commands':['bash -c '+shlex.quote(script)],'executionTimeout':['600']}, f)
PY
command_id=$(aws ssm send-command --region "$AWS_REGION" --document-name AWS-RunShellScript --instance-ids "$EC2_INSTANCE_ID" --parameters "file://$RUNNER_TEMP/ssm-parameters.json" --timeout-seconds 600 --query 'Command.CommandId' --output text)
echo "SSM command submitted: $command_id"
for attempt in $(seq 1 120); do
  status=$(aws ssm get-command-invocation --region "$AWS_REGION" --command-id "$command_id" --instance-id "$EC2_INSTANCE_ID" --query Status --output text 2>/dev/null || true)
  case "$status" in
    Success) aws ssm get-command-invocation --region "$AWS_REGION" --command-id "$command_id" --instance-id "$EC2_INSTANCE_ID" --query StandardOutputContent --output text; exit 0 ;;
    Failed|Cancelled|TimedOut|Cancelling) echo "SSM deployment: $status" >&2; aws ssm get-command-invocation --region "$AWS_REGION" --command-id "$command_id" --instance-id "$EC2_INSTANCE_ID" --query '[StandardOutputContent,StandardErrorContent]' --output json >&2; exit 1 ;;
  esac
  sleep 5
done
echo 'Timed out waiting for the SSM deployment result.' >&2
exit 1
