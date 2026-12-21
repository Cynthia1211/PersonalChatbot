#!/usr/bin/env bash
# Run once in AWS CloudShell after reviewing this file. Never contains access keys.
set -Eeuo pipefail
export AWS_PAGER=''
region=us-east-2
account=416338380451
instance=i-0b9fab682afcc0c89
provider="arn:aws:iam::$account:oidc-provider/token.actions.githubusercontent.com"
github_role=personal-chatbot-github-deploy
instance_role=personal-chatbot-ec2-ssm
profile=personal-chatbot-ec2-ssm
actual=$(aws sts get-caller-identity --query Account --output text)
[[ "$actual" == "$account" ]] || { echo "Wrong AWS account: $actual; expected $account" >&2; exit 1; }
aws ec2 describe-instances --region "$region" --instance-ids "$instance" --query 'Reservations[0].Instances[0].InstanceId' --output text >/dev/null
existing=$(aws ec2 describe-iam-instance-profile-associations --region "$region" --filters "Name=instance-id,Values=$instance" --query 'IamInstanceProfileAssociations[?State!=`disassociated`].AssociationId' --output text)
[[ -z "$existing" || "$existing" == None ]] || { echo 'Instance already has an IAM profile; stop and inspect it.' >&2; exit 1; }
for role in "$github_role" "$instance_role"; do
  if aws iam get-role --role-name "$role" >/dev/null 2>&1; then echo "Role $role already exists; stop and inspect it." >&2; exit 1; fi
done
if aws iam get-instance-profile --instance-profile-name "$profile" >/dev/null 2>&1; then echo 'Instance profile already exists; stop and inspect it.' >&2; exit 1; fi
provider_found=$(aws iam list-open-id-connect-providers --query "OpenIDConnectProviderList[?Arn=='$provider'].Arn | [0]" --output text)
if [[ "$provider_found" == None || -z "$provider_found" ]]; then
  echo 'Creating GitHub OIDC provider...'
  aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com --client-id-list sts.amazonaws.com >/dev/null
else
  audiences=$(aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$provider" --query ClientIDList --output text)
  [[ " $audiences " == *' sts.amazonaws.com '* ]] || { echo 'Existing GitHub OIDC provider lacks sts.amazonaws.com audience; stop and inspect it.' >&2; exit 1; }
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cat > "$work/github-trust.json" <<'JSON'
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Federated":"arn:aws:iam::416338380451:oidc-provider/token.actions.githubusercontent.com"},"Action":"sts:AssumeRoleWithWebIdentity","Condition":{"StringEquals":{"token.actions.githubusercontent.com:aud":"sts.amazonaws.com","token.actions.githubusercontent.com:sub":"repo:Cynthia1211@196661211/PersonalChatbot@1504865686:ref:refs/heads/main"}}}]}
JSON
cat > "$work/github-policy.json" <<'JSON'
{"Version":"2012-10-17","Statement":[{"Sid":"RunDeploymentOnOneInstance","Effect":"Allow","Action":"ssm:SendCommand","Resource":["arn:aws:ssm:us-east-2::document/AWS-RunShellScript","arn:aws:ec2:us-east-2:416338380451:instance/i-0b9fab682afcc0c89"]},{"Sid":"ReadCommandStatus","Effect":"Allow","Action":"ssm:GetCommandInvocation","Resource":"*"}]}
JSON
cat > "$work/ec2-trust.json" <<'JSON'
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}
JSON
echo 'Creating GitHub deployment role and restricted SSM policy...'
aws iam create-role --role-name "$github_role" --assume-role-policy-document "file://$work/github-trust.json" >/dev/null
aws iam put-role-policy --role-name "$github_role" --policy-name personal-chatbot-ssm-deploy --policy-document "file://$work/github-policy.json"
echo 'Creating EC2 SSM role and instance profile...'
aws iam create-role --role-name "$instance_role" --assume-role-policy-document "file://$work/ec2-trust.json" >/dev/null
aws iam attach-role-policy --role-name "$instance_role" --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
aws iam create-instance-profile --instance-profile-name "$profile" >/dev/null
aws iam add-role-to-instance-profile --instance-profile-name "$profile" --role-name "$instance_role"
echo 'Waiting for IAM propagation, then associating profile with the EC2 instance...'
associated=0
for attempt in $(seq 1 12); do
  if aws ec2 associate-iam-instance-profile --region "$region" --instance-id "$instance" --iam-instance-profile "Name=$profile" >/dev/null 2>"$work/associate-error"; then associated=1; break; fi
  sleep 5
done
if [[ "$associated" != 1 ]]; then cat "$work/associate-error" >&2; echo 'IAM resources were created; contact your assistant before retrying.' >&2; exit 1; fi
echo 'AWS roles created and instance profile associated. SSM registration may take a few minutes.'
