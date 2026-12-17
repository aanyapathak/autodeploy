# Deployment & Clean Installation Runbook

## 1. Local Development & Two-Slot Rollout (Windows PowerShell)

```powershell
# 1. Install Python dependencies (optional if already installed globally)
python -m pip install -r requirements.lock

# 2. Build the React operator dashboard
Set-Location .\web
npm.cmd ci
npm.cmd run build
Set-Location ..

# 3. Run the unified verification suite (works in CI and locally)
python .\scripts\verify.py

# 4. Start LaunchControl (control plane + local two-slot runner on loopback 127.0.0.1:8000)
python -m platform.server
```

### Bootstrap & Demo Accounts
- On a blank database (`seed_accounts=False`), open `http://127.0.0.1:8000` and create the initial administrator account via the setup form (`POST /api/auth/bootstrap`).
- With default local demo seeding (`seed_demo=True`), synthetic local accounts (`admin`, `operator`, `viewer`) are created for local testing only. Change or remove seeded users before network exposure.

## 2. Containerized Control-Plane Deployment (Linux / Cluster / HTTPS)

For network-facing deployments, terminate TLS in front of port `8000` (e.g., Caddy/Nginx/ALB HTTPS), set `LAUNCHCONTROL_TRUSTED_ORIGINS=https://deploy.example.com`, supply a strong `CONTROL_DB_PASSWORD`, and keep `control-db` and worker runtimes off public ingress:

```bash
docker compose -f compose.platform.yaml up --build -d
```

## 3. AWS ECS Fargate Deployment (Terraform)

Run from `infra/bootstrap` once, then from `infra/environments/staging` or `infra/environments/demo`:

```bash
terraform fmt -check -recursive infra/
terraform -chdir=infra/environments/staging init -backend-config=backend.hcl
terraform -chdir=infra/environments/staging validate
terraform -chdir=infra/environments/staging plan -out=reviewed.tfplan
terraform -chdir=infra/environments/staging apply reviewed.tfplan
```
