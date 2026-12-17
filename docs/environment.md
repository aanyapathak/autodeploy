# Tested Runtime Environment

Verified on **2026-12-17** on Windows (`C:\Users\Aanya Pathak\OneDrive\Desktop\projects26\Application Deployment Platform`):

| Tool / Component | Status | Measured Version / Notes |
|---|---|---|
| Python | Installed | `3.14.6` (Docker container image pins `python:3.13.18-slim-bookworm`) |
| FastAPI / Starlette / Uvicorn | Installed & Locked | `fastapi==0.141.1`, `starlette==1.6.0`, `uvicorn==0.52.4` (`requirements.lock`) |
| Node.js / npm | Installed | `v24.19.0` / `npm 11.17.0` (`web/package-lock.json`) |
| Playwright | Installed | `1.63.0` (Chromium headless verified) |
| Git | Installed | `2.55.0.windows.3` |
| Docker CLI | Installed (Daemon Stopped) | `Docker version 29.6.2` (Linux engine npipe offline during run; PostgreSQL container checks skipped cleanly) |
| Terraform CLI | Not Installed | `terraform` not found on PATH; HCL validated structurally & via CI workflow |
| AWS CLI / Credentials | Not Installed | `aws` not found on PATH; live AWS ECS apply/run marked `BLOCKED` |
