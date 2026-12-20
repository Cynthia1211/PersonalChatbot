# Amazon Linux 2023 deployment

This deployment runs Python directly on EC2 with a virtual environment and systemd. No Docker, image registry, or ECS is used. GitHub Actions runs tests, packages the committed files, uploads them over SSH, installs dependencies in a new release, switches a symlink, and restarts the service. A failed restart or `/health` check attempts to restore the previous release. Deployments restart the process, so in-memory chat history and local rate-limit state are lost.

## 1. Launch EC2

- Choose Amazon Linux 2023 **standard** AMI (not minimal), with a supported x86_64 or arm64 instance. Start with at least 1 GiB RAM and enough EBS space for several Python virtual environments; confirm actual memory and cost in AWS.
- Create/download an EC2 admin key pair and keep its `.pem` private. The default SSH user is `ec2-user`.
- Attach an Elastic IP for a stable address. EC2, EBS, public IPv4, network and other resources can incur charges; verify your account's current allowances and estimated charges.
- Security group: allow TCP 80 and 443 from the internet for HTTPS. Port 8000 must not be exposed publicly. Allow SSH from your IP for setup. GitHub-hosted Actions runners have changing public IPs: a rule limited to your home IP will **not** allow this SSH-based workflow. To use it you must arrange SSH access for the runners; opening port 22 publicly broadens exposure and should only be done with key-only login and a dedicated deployment user. For a private deployment path consider SSM or a self-hosted runner instead; this repository does not configure those alternatives.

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

One option is to copy your existing local `.env` over SSH and then edit the production values. From your computer, in the repository directory:

```bash
ssh -i /path/to/ec2-admin.pem ec2-user@EC2_PUBLIC_IP 'umask 077; cat > ~/personal-chatbot.env' < .env
```

On EC2:

```bash
sudo install -o root -g root -m 600 ~/personal-chatbot.env /etc/personal-chatbot.env
rm -f ~/personal-chatbot.env
sudo nano /etc/personal-chatbot.env
```

Systemd reads this file at service startup; after changing it, run `sudo systemctl restart personal-chatbot.service` (this resets in-memory chat sessions).

## 4. Configure HTTPS

On this EC2 instance, Caddy was installed from the official Linux x86_64 static binary, with the official Caddy systemd unit. Its configuration is `/etc/caddy/Caddyfile`, matching `deploy/Caddyfile`. Validate updates with `sudo caddy validate --config /etc/caddy/Caddyfile` and reload with `sudo systemctl reload caddy`. Static installations do not receive operating system package updates automatically; monitor Caddy security releases and update the binary. See https://caddyserver.com/docs/install#static-binaries.

Caddy needs the DNS record pointing to EC2 and inbound TCP 80/443 to obtain and renew a public certificate. It listens publicly and reverse-proxies to `127.0.0.1:8000`; Uvicorn is not exposed directly. Verify SSE remains incremental through the proxy. Do not replace an existing Caddy configuration blindly.

## 5. GitHub Actions SSH key and secrets

Use a dedicated deploy SSH key, not the EC2 admin key. Generate an Ed25519 key on your own computer; add only its **public** key to `/home/chatdeploy/.ssh/authorized_keys` on EC2 with correct ownership and permissions. The private key must be available to the headless workflow and is stored only in GitHub Actions Secrets. Treat this key as sensitive: whoever has it can deploy code as the service user.

For example, on your computer create a dedicated key with an empty passphrase (the unattended workflow cannot enter a passphrase):

```bash
ssh-keygen -t ed25519 -f ~/.ssh/personal-chatbot-deploy -C personal-chatbot-deploy
scp -i /path/to/ec2-admin.pem ~/.ssh/personal-chatbot-deploy.pub ec2-user@EC2_PUBLIC_IP:/tmp/personal-chatbot-deploy.pub
```

On EC2, install its public key:

```bash
sudo install -d -o chatdeploy -g chatdeploy -m 700 /home/chatdeploy/.ssh
sudo sh -c 'cat /tmp/personal-chatbot-deploy.pub >> /home/chatdeploy/.ssh/authorized_keys'
sudo chown chatdeploy:chatdeploy /home/chatdeploy/.ssh/authorized_keys
sudo chmod 600 /home/chatdeploy/.ssh/authorized_keys
rm /tmp/personal-chatbot-deploy.pub
```

Test `ssh -i ~/.ssh/personal-chatbot-deploy chatdeploy@EC2_PUBLIC_IP` from your computer while its IP is allowed by the security group. Keep the admin key separate.

Before configuring `EC2_KNOWN_HOSTS`, verify the server's SSH host-key fingerprint through a trusted EC2 console/session. The value must be a complete OpenSSH known_hosts line for the exact `EC2_HOST` used below. Do not trust unverified `ssh-keyscan` output; SSH host-key checking stays enabled.

For instance, compare the fingerprint shown on EC2 by `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` with the fingerprint of a locally collected line:

```bash
ssh-keyscan -t ed25519 EC2_PUBLIC_IP > /tmp/personal-chatbot-known-hosts
ssh-keygen -lf /tmp/personal-chatbot-known-hosts
```

Only after matching the fingerprints, use the entire contents of that file as `EC2_KNOWN_HOSTS`. On macOS, `pbcopy < /tmp/personal-chatbot-known-hosts` copies it. Similarly, `pbcopy < ~/.ssh/personal-chatbot-deploy` copies the private key for the GitHub secret; do not paste it in chat.

In the repository's **Settings → Secrets and variables → Actions**, add:

| Secret | Value |
| --- | --- |
| `EC2_HOST` | Elastic IP or DNS name reachable by GitHub Actions |
| `EC2_USER` | `chatdeploy` |
| `EC2_SSH_PRIVATE_KEY` | Complete dedicated deploy private key |
| `EC2_KNOWN_HOSTS` | Verified complete known_hosts line for EC2_HOST |

Never put your API keys in these SSH secrets; the application reads them from the server environment file. If using a private repository, GitHub Actions still uploads the checked-out commit and EC2 needs no GitHub access token.

## 6. Deploy and verify

After the one-time setup, push the workflow and deployment files to `main` or run the workflow manually on `main`. Pull requests run tests only; pushes and manual runs on `main` test then deploy. Do not push the workflow before the server and secrets are ready unless an expected failed deployment is acceptable.

The workflow uploads a `git archive` of tracked files; `.env` and the ignored local knowledge data are not included. Each deployment creates a release directory under `/opt/personal-chatbot/releases`. Old releases are retained for rollback and consume disk; inspect disk usage and clean up old releases carefully when needed.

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

- Chat history lives in one process and is lost on restart/deploy; run a single worker. The app's in-memory contact rate limit also resets on restart. For production-grade continuity or multiple workers, use shared storage and gateway rate limiting.
- GitHub Actions `/health` deployment check does not test external dependencies or guarantee semantic correctness. No zero-downtime deployment is provided.
- The workflow installs unpinned dependencies on GitHub and EC2 at different times; exact transitive versions may differ. Add a lock file for reproducible releases.
- Each deploy needs an SSH connection. A GitHub-hosted runner has no stable source IP; do not assume that allowing only your home IP works.
