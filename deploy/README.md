# Amazon Linux 2023 deployment

This deployment runs Python directly on EC2 with a virtual environment and systemd. No Docker, image registry, or ECS is used. GitHub Actions tests the commit, assumes an AWS role through OIDC, and uses Systems Manager to deploy the verified public GitHub archive. EC2 installs dependencies in a new release, switches a symlink, and restarts the service. A failed restart or `/health` check attempts to restore the previous release. Deployments restart the process, so in-memory chat history and local rate-limit state are lost.

## 1. Launch EC2

- Choose Amazon Linux 2023 **standard** AMI (not minimal), with a supported x86_64 or arm64 instance. Start with at least 1 GiB RAM and enough EBS space for several Python virtual environments; confirm actual memory and cost in AWS.
- Create/download an EC2 admin key pair and keep its `.pem` private. The default SSH user is `ec2-user`.
- Attach an Elastic IP for a stable address. EC2, EBS, public IPv4, network and other resources can incur charges; verify your account's current allowances and estimated charges.
- Security group: allow TCP 80 and 443 from the internet for HTTPS. Do not expose port 8000. SSH can remain restricted to your IP for manual administration and environment synchronization; GitHub Actions uses SSM rather than SSH.

## 2. DNS in Alibaba Cloud

In the DNS settings of `yuezhang.site`, add an A record:

- Host: `api`
- Type: `A`
- Value: the EC2 Elastic IP
- Line: default; TTL: default

This creates `api.yuezhang.site`. Keep existing `www`, Resend and email DNS records intact. Wait for DNS to resolve to the EC2 address before configuring HTTPS.

## 3. Prepare the server once

Connect from your computer using the admin EC2 key, replacing placeholders:

```bash
ssh -i /path/to/ec2-admin.pem ec2-user@EC2_PUBLIC_IP
```

Install Python 3.12 and utilities:

```bash
sudo dnf install -y python3.12 python3.12-pip tar gzip
python3.12 --version
```

The standard AMI already provides `curl` via `curl-minimal`; installing the separate `curl` package can conflict with it. Do not replace `/usr/bin/python3`: AL2023 uses it for system tools.

Create a dedicated deployment user and workspace:

```bash
sudo useradd --create-home --shell /bin/bash chatdeploy
sudo install -d -o chatdeploy -g chatdeploy -m 700 /opt/personal-chatbot
sudo install -d -o chatdeploy -g chatdeploy -m 700 /opt/personal-chatbot/incoming /opt/personal-chatbot/releases
```

The GitHub deployment user needs permission to restart only this service. Create `/tmp/personal-chatbot-sudoers` on EC2 with the following line:

```text
chatdeploy ALL=(root) NOPASSWD: /usr/bin/systemctl restart personal-chatbot.service, /usr/bin/systemctl stop personal-chatbot.service
```

Validate before installing:

```bash
sudo visudo -cf /tmp/personal-chatbot-sudoers
sudo install -o root -g root -m 440 /tmp/personal-chatbot-sudoers /etc/sudoers.d/personal-chatbot
```

From your computer, in the repository directory, copy the service file to EC2:

```bash
scp -i /path/to/ec2-admin.pem deploy/personal-chatbot.service ec2-user@EC2_PUBLIC_IP:/tmp/personal-chatbot.service
```

On EC2, install it and enable it:

```bash
sudo install -o root -g root -m 644 /tmp/personal-chatbot.service /etc/systemd/system/personal-chatbot.service
```

Then run:

```bash
sudo systemctl daemon-reload
sudo systemctl enable personal-chatbot.service
```

Do not start it yet: the first deployment creates the `current` release.

### Server environment

Create `/etc/personal-chatbot.env` as root with permissions `600`, containing the production settings from `.env.example` and your actual server-side keys. Use `KNOWLEDGE_BACKEND=supabase`, since the private local `knowledge_sources/data/` directory is not in Git. Include your website origin in `ALLOWED_ORIGINS`, for example `https://www.yuezhang.site`. Do not place this file in Git, in the archive, or in the web root. Never paste its contents into GitHub logs or chat.

To synchronize the server configuration from your computer, set these local-only values in the project `.env`:

- `DEPLOY_EC2_HOST`: the EC2 public IP or hostname.
- `DEPLOY_EC2_USER`: the EC2 administrator user, typically `ec2-user`.
- `DEPLOY_EC2_SSH_KEY`: the local path to the EC2 administrator private key; `~` is supported.
- `DEPLOY_EC2_HOST_KEY_SHA256`: the independently verified SSH host-key fingerprint.

Create the project `.venv` and install `requirements.txt`, then run:

```bash
bash deploy/sync-env.sh
```

The script reads these settings from `.env`, checks the pinned server fingerprint, and asks for confirmation. It excludes `DEPLOY_` variables from the file sent to EC2, installs the remaining settings as root-only, restarts the service, and checks `/health`. On a failed restart or health check it attempts to restore the previous environment. It replaces the complete server file, so keep production values such as `KNOWLEDGE_BACKEND=supabase` and production `ALLOWED_ORIGINS` in the local `.env`. The health check confirms only that the service is running; it does not validate Gemini, Supabase, or Resend credentials. Restarting clears in-memory sessions. The script is manual and is not run by GitHub Actions. Rate-limit settings are applied after synchronization and restart; keep `RATE_LIMIT_DB_PATH` in a persistent directory writable by `chatdeploy`.

If the EC2 IP changes, update `DEPLOY_EC2_HOST` and the DNS record. If the server is replaced and its SSH host key changes, independently verify its new fingerprint before updating `DEPLOY_EC2_HOST_KEY_SHA256`. GitHub Actions does not read your local `.env`; its SSM instance ID, region and OIDC role are configured separately in `.github/workflows/deploy-ec2.yml`.


## 4. Configure HTTPS

On this EC2 instance, Caddy was installed from the official Linux x86_64 static binary, with the official Caddy systemd unit. Its configuration is `/etc/caddy/Caddyfile`, matching `deploy/Caddyfile`. Validate updates with `sudo caddy validate --config /etc/caddy/Caddyfile` and reload with `sudo systemctl reload caddy`. Static installations do not receive operating system package updates automatically; monitor Caddy security releases and update the binary. See https://caddyserver.com/docs/install#static-binaries.

Caddy needs the DNS record pointing to EC2 and inbound TCP 80/443 to obtain and renew a public certificate. It listens publicly and reverse-proxies to `127.0.0.1:8000`; Uvicorn is not exposed directly. Verify SSE remains incremental through the proxy. Do not replace an existing Caddy configuration blindly.

## 5. Configure GitHub OIDC and Systems Manager

`deploy/setup-aws-cloudshell.sh` is a one-time setup script for the existing instance and AWS account. Review it before running it in AWS CloudShell under account `416338380451`. It creates or reuses the GitHub OIDC provider, creates the GitHub deployment role with an immutable repository-ID and `main` branch trust condition, gives it permission to send `AWS-RunShellScript` to the specified EC2 instance, creates an EC2 role with `AmazonSSMManagedInstanceCore`, and associates its instance profile. The script stops if the chosen roles or instance profile already exist or the instance already has a profile; resolve existing resources before retrying. If setup fails midway, inspect the resources already created before rerunning.

The role's SSM command permission allows commands to execute as root on that instance. Restrict who can modify or push to the trusted GitHub branch. The GitHub workflow uses short-lived OIDC credentials and needs no AWS access keys or SSH secrets. EC2 needs outbound HTTPS to reach SSM, GitHub and PyPI. The deployment downloads a public, commit-specific GitHub archive and checks it against the digest computed by the runner. A private repository needs a different authenticated artifact source.

## 6. Deploy and verify

After the one-time AWS setup and SSM registration, push the workflow and deployment files to `main` or run the workflow manually on `main`. Pull requests run tests only; pushes and manual runs on `main` test then deploy. Complete the AWS role setup and SSM registration before triggering a deployment.

The workflow and EC2 download a public commit archive; `.env` and ignored local knowledge data are not included. Both sides verify the archive digest before running the deployment script. Each deployment creates a release directory under `/opt/personal-chatbot/releases`. Old releases are retained for rollback and consume disk; inspect disk usage and clean up old releases carefully when needed.

Verify:

```bash
curl -i https://api.yuezhang.site/health
curl -N -X POST https://api.yuezhang.site/api/chat/stream \
  -H 'Content-Type: application/json' \
  -d '{"message":"Hello"}'
sudo systemctl status personal-chatbot.service
sudo journalctl -u personal-chatbot.service -n 100 --no-pager
```

The `/health` check only confirms the process is serving HTTP. It does not verify Gemini, Supabase, or Resend. Test a personal question and a contact submission separately after configuring them. Do not send a real contact email unless intended.

Set the frontend endpoint to `https://api.yuezhang.site/api/chat/stream`, and use the same base origin for `/api/contact`.

## Limitations

- Chat history lives in one process and is lost on restart/deploy; run a single worker. Chat and contact rate limits persist in the configured SQLite file in the service user's home directory. Multiple instances need shared rate-limit enforcement.
- GitHub Actions `/health` deployment check does not test external dependencies or guarantee semantic correctness. No zero-downtime deployment is provided.
- The workflow installs unpinned dependencies on GitHub and EC2 at different times; exact transitive versions may differ. Add a lock file for reproducible releases.
- OIDC and SSM must be configured before this workflow can deploy; the EC2 instance must remain registered as an SSM managed node. Changing the GitHub repository visibility to private requires another artifact source.
