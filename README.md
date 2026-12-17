# LaunchControl — Application Deployment Platform

LaunchControl is a release management and application deployment platform designed to make application updates safer, more observable, and recoverable.

It provides a controlled deployment workflow that allows operators to register immutable application artifacts, review proposed changes, deploy releases, monitor application health, and automatically recover from failed deployments. Built around a local two-slot rollout architecture, LaunchControl validates both application readiness and real business transactions before considering a release successful.

## Key Features

- **Immutable Artifact Management:** Validates application artifacts using image digests and maintains release provenance.
- **Controlled Deployments:** Supports release previews, environment-specific deployments, and two-slot rollout management.
- **Automated Health & Business Gates:** Evaluates application readiness alongside actual business operations.
- **Automatic Rollback:** Detects failed releases and restores the last known-good revision, verifying recovery through the externally served application.
- **Durable Release Management:** Persists release records, deployment states, environment history, and recovery evidence.
- **Operator Dashboard:** Provides environment overviews, release details, artifact information, deployment history, and operational controls.
- **Role-Based Access Control:** Supports administrator, operator, and viewer permissions.
- **Deployment Observability:** Captures release identities, individual gate results, structured logs, and deployment timings.
- **Recovery Verification:** Ensures a recovered application can serve its expected revision, retrieve existing records, and complete new business transactions.
- **Infrastructure as Code:** Includes an AWS ECS Fargate deployment profile with Terraform.

## Architecture

LaunchControl combines a Python-based backend, a React/TypeScript operator interface, a persistent release controller, and deployment adapters.

The local deployment architecture uses a two-slot rollout model to validate candidate releases before routing application traffic to them. Release state and deployment metadata are persisted to support recovery and controller restarts.

The platform also includes an AWS ECS Fargate integration profile for managed deployment environments.

## Technology Stack

- **Backend:** Python, ASGI
- **Frontend:** React, TypeScript, Vite
- **Database:** SQLite, PostgreSQL
- **Deployment:** Docker, Docker Compose
- **Infrastructure as Code:** Terraform
- **Cloud Deployment:** AWS ECS Fargate
- **Testing:** Python unittest, Playwright
- **Release Strategy:** Two-slot / Blue-Green deployment

## Verification

The local product journey has been verified through automated tests and browser-based testing.

- 26 automated tests passed.
- 3 PostgreSQL/Docker lifecycle tests skipped because the Docker Desktop Linux engine was unavailable.
- 10/10 benchmarked successful releases completed.
- 4 verified automatic rollbacks.
- 1 intentionally failed recovery recorded.
- 0 errors across 164 concurrent load operations.
- 8 automated Playwright browser QA steps passed.

Live AWS deployment and cloud-side Terraform validation remain pending an authorized AWS environment and the required tooling.

## Running Locally

Run the verification suite:

```powershell
python .\scripts\verify.py
```

Start the application:

```powershell
python -m platform.server
```

Open the dashboard:

```text
http://127.0.0.1:8000
```

## Project Objective

The central objective of LaunchControl is to ensure that an application deployment is not considered successful merely because a server starts or a health endpoint responds.

A release must pass its business checks, serve the intended immutable revision, and demonstrate verified recovery when something goes wrong.

**Deploy with confidence. Verify every release. Recover safely.**
