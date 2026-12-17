"""LaunchControl FastAPI control-plane API and same-origin static dashboard server."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from platform.adapters.ecs import EcsFargateAdapter
from platform.adapters.local_slots import AllowlistedRunner, LocalTwoSlotAdapter
from platform.artifacts import ArtifactValidationError, build_release_manifest
from platform.auth import AuthError, AuthService
from platform.controller import ControllerError, ReleaseController

SESSION_COOKIE = "lc_session"
ROOT_DIR = Path(__file__).resolve().parents[1]
WEB_DIST_DIR = ROOT_DIR / "web" / "dist"


def _default_trusted_origins():
    raw = os.getenv("LAUNCHCONTROL_TRUSTED_ORIGINS", "")
    if raw.strip():
        return {o.strip().rstrip("/") for o in raw.split(",") if o.strip()}
    return {
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://testserver",
    }


def seed_default_workspace(store, runner: AllowlistedRunner, controller: ReleaseController, *, seed_accounts=True):
    """Seed synthetic demo environments, artifacts, and initial known-good release for local/demo use."""
    store.ensure_environment(
        name="test-site",
        display_label="Test site (Local two-slot)",
        target_type="local_two_slot",
        disposable=True,
        requires_admin=False,
    )
    runner.ensure_environment_runtime("test-site")

    store.ensure_environment(
        name="staging",
        display_label="Staging (Local two-slot)",
        target_type="local_two_slot",
        disposable=False,
        requires_admin=False,
    )
    runner.ensure_environment_runtime("staging")

    store.ensure_environment(
        name="demo-ecs",
        display_label="Demo (AWS ECS Fargate profile)",
        target_type="ecs_fargate",
        disposable=False,
        requires_admin=True,
        external_url="https://demo-ecs.example.invalid",
        target_config={
            "account_id": "123456789012",
            "region": "us-east-1",
            "cluster": "launchcontrol-demo",
            "service": "reference-api",
            "ecr_repository": "123456789012.dkr.ecr.us-east-1.amazonaws.com/launchcontrol-api",
            "task_family": "launchcontrol-api-demo",
            "execution_role_arn": "arn:aws:iam::123456789012:role/launchcontrol-ecs-exec",
            "task_role_arn": "arn:aws:iam::123456789012:role/launchcontrol-ecs-task",
            "alb_url": "https://demo-ecs.example.invalid",
        },
    )

    sample_artifacts = [
        {
            "artifact_id": "app-v1-good",
            "display_name": "Service Request API v1.0 (Baseline)",
            "image_digest": "sha256:" + "1" * 64,
            "digest_source": "registry_manifest",
            "image_tag_display": "v1.0.0",
            "image_config_id": "sha256:" + "9" * 64,
            "commit_sha": "929efe768894ac82cdf39f7537c2ef1c716539de",
            "configuration_version": "cfg-2026.12.01",
            "schema_version": 2,
            "compatible_schema_range": [1, 2],
            "fault_mode": "none",
            "notes": "Verified baseline release with persistent SQLite/PostgreSQL requests.",
            "created_by": "seed",
        },
        {
            "artifact_id": "app-v2-good",
            "display_name": "Service Request API v1.1 (Healthy update)",
            "image_digest": "sha256:" + "2" * 64,
            "digest_source": "registry_manifest",
            "image_tag_display": "v1.1.0",
            "image_config_id": "sha256:" + "8" * 64,
            "commit_sha": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
            "configuration_version": "cfg-2026.12.11",
            "schema_version": 2,
            "compatible_schema_range": [1, 2],
            "fault_mode": "none",
            "notes": "Expand-compatible release with ASGI runtime and enhanced diagnostics.",
            "created_by": "seed",
        },
        {
            "artifact_id": "app-v3-broken-business",
            "display_name": "Service Request API v1.2-fault (Broken save/read)",
            "image_digest": "sha256:" + "3" * 64,
            "digest_source": "registry_manifest",
            "image_tag_display": "v1.2.0-rc-broken",
            "image_config_id": "sha256:" + "7" * 64,
            "commit_sha": "bad000111222333444555666777888999aaabbb",
            "configuration_version": "cfg-2026.12.17-fault",
            "schema_version": 2,
            "compatible_schema_range": [1, 2],
            "fault_mode": "business",
            "notes": "Practice build for Test site: liveness/readiness pass while business save returns 503.",
            "created_by": "seed",
        },
        {
            "artifact_id": "app-v4-readiness-fail",
            "display_name": "Service Request API v1.3-fault (Readiness 503)",
            "image_digest": "sha256:" + "4" * 64,
            "digest_source": "registry_manifest",
            "image_tag_display": "v1.3.0-rc-notready",
            "image_config_id": "sha256:" + "6" * 64,
            "commit_sha": None,
            "configuration_version": "cfg-2026.12.17-notready",
            "schema_version": 2,
            "compatible_schema_range": [1, 2],
            "fault_mode": "readiness",
            "notes": "Practice build for Test site: fails /ready probe before route switch.",
            "created_by": "seed",
        },
    ]
    for art in sample_artifacts:
        if not store.get_artifact(art["artifact_id"]):
            store.save_artifact(art)

    if seed_accounts and store.count_users() == 0:
        auth = AuthService(store)
        auth.bootstrap_admin("admin", "AdminPass!2026")
        admin_sess = auth.login("admin", "AdminPass!2026")
        auth.create_user(admin_sess, "operator", "OperatorPass!2026", "operator")
        auth.create_user(admin_sess, "viewer", "ViewerPass!2026", "viewer")
        auth.logout(admin_sess["session_id"])

    # Deploy initial healthy baseline on test-site & staging if empty so Overview has real live state.
    for env_name in ("test-site", "staging"):
        env_rec = store.get_environment(env_name)
        if not env_rec["current_release_id"]:
            controller.submit_release(
                environment=env_name,
                artifact_id="app-v1-good",
                actor="system-bootstrap",
                idempotency_key=f"bootstrap-{env_name}-v1",
                observation_seconds=0.01,
            )


def _sanitize_release_report(release, events, env_rec):
    return {
        "release_id": release["release_id"],
        "environment": release["environment"],
        "environment_label": env_rec["display_label"] if env_rec else release["environment"],
        "action": release["action"],
        "status": release["status"],
        "target_digest": release["target_digest"],
        "target_config_version": release["target_config_version"],
        "target_schema_version": release["target_schema_version"],
        "previous_release_id": release["previous_release_id"],
        "previous_digest": release["previous_digest"],
        "routed_digest": release["routed_digest"],
        "routed_slot": release["routed_slot"],
        "failed_gate": release["failed_gate"],
        "failure_reason": release["failure_reason"],
        "recovered_release": release["recovery_target_release_id"],
        "recovery_verified": release["recovery_verified"],
        "rollback_reason": release["rollback_reason"],
        "pre_existing_record_id": release["pre_existing_record_id"],
        "smoke_record_id": release["smoke_record_id"],
        "synthetic_checks": True,
        "timings_seconds": release["timings"],
        "gates": release["gates"],
        "timeline": events,
        "logs": release["logs"],
        "started_at": release["started_at"],
        "finished_at": release["finished_at"],
    }


def create_platform_app(
    database_url=None,
    data_dir=None,
    ecs_client=None,
    seed_demo=True,
    seed_accounts=True,
    web_dist_dir=None,
):
    from platform.store import PlatformStore

    resolved_db = database_url or os.getenv("LAUNCHCONTROL_DATABASE_URL", "sqlite:///data/launchcontrol.sqlite3")
    resolved_dir = Path(data_dir or os.getenv("LAUNCHCONTROL_DATA_DIR", "data/runtime"))
    dist_dir = Path(web_dist_dir) if web_dist_dir else WEB_DIST_DIR

    store = PlatformStore(resolved_db)
    store.migrate()
    runner = AllowlistedRunner(store, resolved_dir)
    adapters = {
        "local_two_slot": LocalTwoSlotAdapter(store, runner),
        "ecs_fargate": EcsFargateAdapter(store, client=ecs_client),
    }
    controller = ReleaseController(store, adapters)
    auth = AuthService(store)
    trusted_origins = _default_trusted_origins()

    if seed_demo:
        seed_default_workspace(store, runner, controller, seed_accounts=seed_accounts)
    reconciliation = controller.reconcile_all()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            runner.shutdown_all()

    app = FastAPI(title="LaunchControl Platform", version="1.0.0", lifespan=lifespan)
    app.state.store = store
    app.state.runner = runner
    app.state.controller = controller
    app.state.auth = auth
    app.state.reconciliation = reconciliation

    def _get_session(request: Request):
        sid = request.cookies.get(SESSION_COOKIE)
        return auth.authenticate_session(sid)

    def _require_auth(request: Request):
        sess = _get_session(request)
        if not sess:
            raise AuthError("unauthorized", "Sign in required", 401)
        return sess

    def _require_mutation(request: Request, allowed_roles):
        sess = _require_auth(request)
        origin = request.headers.get("origin")
        if origin:
            norm_origin = origin.rstrip("/")
            host = request.headers.get("host", "")
            same_host_http = f"http://{host}"
            same_host_https = f"https://{host}"
            if norm_origin not in trusted_origins and norm_origin not in {same_host_http, same_host_https}:
                raise AuthError("untrusted_origin", f"Origin {norm_origin} is not trusted", 403)
        auth.require_csrf(sess, request.headers.get("x-csrf-token"))
        if sess["role"] not in allowed_roles:
            raise AuthError("forbidden", f"Role {sess['role']} cannot perform this action", 403)
        return sess

    @app.exception_handler(AuthError)
    async def auth_exc_handler(_request: Request, exc: AuthError):
        return JSONResponse(status_code=exc.status_code, content={"error": exc.code, "message": exc.message})

    @app.exception_handler(ControllerError)
    async def ctrl_exc_handler(_request: Request, exc: ControllerError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.code, "message": exc.message, "details": exc.details},
        )

    @app.exception_handler(ArtifactValidationError)
    async def art_exc_handler(_request: Request, exc: ArtifactValidationError):
        return JSONResponse(status_code=400, content={"error": "invalid_artifact", "message": str(exc)})

    @app.get("/api/health")
    async def api_health():
        leases = store.list_leases()
        active_leases = [l for l in leases if l["released_at"] is None]
        return {
            "status": "ok",
            "database": "postgresql" if store.postgres else "sqlite",
            "active_leases": len(active_leases),
            "reconciled_on_startup": len(app.state.reconciliation),
        }

    @app.get("/api/auth/me")
    async def auth_me(request: Request):
        sess = _get_session(request)
        needs_boot = auth.needs_bootstrap()
        if not sess:
            return {"authenticated": False, "needs_bootstrap": needs_boot, "user": None}
        return {
            "authenticated": True,
            "needs_bootstrap": False,
            "user": {"user_id": sess["user_id"], "username": sess["username"], "role": sess["role"]},
            "csrf_token": sess["csrf_token"],
        }

    @app.post("/api/auth/bootstrap")
    async def auth_bootstrap(request: Request):
        body = await request.json()
        user = auth.bootstrap_admin(body.get("username"), body.get("password"))
        sess = auth.login(body.get("username"), body.get("password"))
        store.record_audit(
            audit_id=f"aud-{uuid4().hex[:12]}",
            actor=user["username"],
            role="admin",
            action="bootstrap_admin",
            outcome="PASS",
        )
        resp = JSONResponse(
            status_code=201,
            content={"user": user, "csrf_token": sess["csrf_token"]},
        )
        resp.set_cookie(SESSION_COOKIE, sess["session_id"], httponly=True, samesite="lax", path="/")
        return resp

    @app.post("/api/auth/login")
    async def auth_login(request: Request):
        body = await request.json()
        sess = auth.login(body.get("username"), body.get("password"))
        store.record_audit(
            audit_id=f"aud-{uuid4().hex[:12]}",
            actor=sess["username"],
            role=sess["role"],
            action="login",
            outcome="PASS",
        )
        resp = JSONResponse(
            status_code=200,
            content={
                "user": {"user_id": sess["user_id"], "username": sess["username"], "role": sess["role"]},
                "csrf_token": sess["csrf_token"],
            },
        )
        resp.set_cookie(SESSION_COOKIE, sess["session_id"], httponly=True, samesite="lax", path="/")
        return resp

    @app.post("/api/auth/logout")
    async def auth_logout(request: Request):
        sess = _get_session(request)
        if sess:
            auth.require_csrf(sess, request.headers.get("x-csrf-token"))
            auth.logout(sess["session_id"])
            store.record_audit(
                audit_id=f"aud-{uuid4().hex[:12]}",
                actor=sess["username"],
                role=sess["role"],
                action="logout",
                outcome="PASS",
            )
        resp = JSONResponse(status_code=200, content={"ok": True})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    @app.get("/api/users")
    async def list_users(request: Request):
        sess = _require_auth(request)
        if sess["role"] != "admin":
            raise AuthError("forbidden", "Admin role required", 403)
        return {"items": store.list_users_public()}

    @app.post("/api/users")
    async def create_user(request: Request):
        sess = _require_mutation(request, {"admin"})
        body = await request.json()
        created = auth.create_user(sess, body.get("username"), body.get("password"), body.get("role"))
        store.record_audit(
            audit_id=f"aud-{uuid4().hex[:12]}",
            actor=sess["username"],
            role=sess["role"],
            action="create_user",
            target_id=created["username"],
            outcome="PASS",
        )
        return JSONResponse(status_code=201, content=created)

    @app.get("/api/overview")
    async def api_overview(request: Request):
        _require_auth(request)
        envs = store.list_environments()
        rows = []
        for env in envs:
            adapter = controller.adapters.get(env["target_type"])
            routed = adapter.read_routed_state(env["name"]) if adapter else {"routed": False}
            latest_rel = store.get_release(env["latest_attempt_release_id"]) if env["latest_attempt_release_id"] else None
            current_art = store.get_artifact(env["current_artifact_id"]) if env["current_artifact_id"] else None
            rows.append(
                {
                    "environment": env["name"],
                    "display_label": env["display_label"],
                    "target_type": env["target_type"],
                    "disposable": env["disposable"],
                    "requires_admin": env["requires_admin"],
                    "generation": env["generation"],
                    "current_release_id": env["current_release_id"],
                    "current_artifact_id": env["current_artifact_id"],
                    "current_display_name": current_art["display_name"] if current_art else None,
                    "healthy_digest": env["current_digest"],
                    "current_config_version": env["current_config_version"],
                    "current_schema_version": env["current_schema_version"],
                    "last_good_release_id": env["last_good_release_id"],
                    "last_good_digest": env["last_good_digest"],
                    "latest_attempt_release_id": env["latest_attempt_release_id"],
                    "latest_attempt_status": env["latest_attempt_status"],
                    "latest_attempt_failed_gate": latest_rel["failed_gate"] if latest_rel else None,
                    "latest_attempt_recovery_verified": latest_rel["recovery_verified"] if latest_rel else None,
                    "business_gate_status": env["business_gate_status"],
                    "routed_state": routed,
                    "external_url": env["external_url"],
                }
            )
        recent = store.list_releases(limit=10, offset=0)
        return {"environments": rows, "recent_releases": recent["items"], "reconciled_on_startup": app.state.reconciliation}

    @app.get("/api/environments")
    async def api_environments(request: Request):
        _require_auth(request)
        envs = store.list_environments()
        leases = {l["environment"]: l for l in store.list_leases()}
        for env in envs:
            adapter = controller.adapters.get(env["target_type"])
            env["routed_state"] = adapter.read_routed_state(env["name"]) if adapter else {"routed": False}
            env["lease"] = leases.get(env["name"])
        return {"items": envs}

    @app.get("/api/environments/{name}/routed")
    async def api_environment_routed(name: str, request: Request):
        _require_auth(request)
        env_rec = store.get_environment(name)
        if not env_rec:
            raise ControllerError("environment_not_found", f"Unknown environment {name}", 404)
        adapter = controller.adapters.get(env_rec["target_type"])
        return adapter.read_routed_state(name)

    @app.post("/api/environments/{name}/reconcile")
    async def api_reconcile_env(name: str, request: Request):
        sess = _require_mutation(request, {"admin", "operator"})
        env_rec = store.get_environment(name)
        if not env_rec:
            raise ControllerError("environment_not_found", f"Unknown environment {name}", 404)
        reports = controller.reconcile_all(actor=sess["username"])
        return {"reconciled": [r for r in reports if r["environment"] == name]}

    @app.get("/api/artifacts")
    async def api_artifacts(request: Request):
        _require_auth(request)
        return {"items": store.list_artifacts()}

    @app.get("/api/artifacts/{artifact_id}")
    async def api_artifact_detail(artifact_id: str, request: Request):
        _require_auth(request)
        art = store.get_artifact(artifact_id)
        if not art:
            raise ControllerError("artifact_not_found", f"Unknown artifact {artifact_id}", 404)
        return art

    @app.post("/api/artifacts")
    async def api_create_artifact(request: Request):
        sess = _require_mutation(request, {"admin", "operator"})
        body = await request.json()
        manifest = build_release_manifest(
            artifact_id=body.get("artifact_id"),
            display_name=body.get("display_name"),
            image_digest=body.get("image_digest"),
            digest_source=body.get("digest_source", "registry_manifest"),
            image_tag_display=body.get("image_tag_display"),
            image_config_id=body.get("image_config_id"),
            oci_descriptor=body.get("oci_descriptor"),
            commit_sha=body.get("commit_sha"),
            configuration_version=body.get("configuration_version"),
            schema_version=int(body.get("schema_version", 2)),
            compatible_schema_range=body.get("compatible_schema_range", [1, 2]),
            environment=body.get("environment", "test-site"),
            fault_mode=body.get("fault_mode", "none"),
            disposable_target=body.get("disposable_target", False),
        )
        saved = store.save_artifact(
            {
                "artifact_id": manifest["artifact_id"],
                "display_name": manifest["display_name"],
                "image_digest": manifest["image_digest"],
                "digest_source": manifest["digest_source"],
                "image_tag_display": manifest["image_tag_display"],
                "image_config_id": manifest["image_config_id"],
                "oci_descriptor": manifest["oci_descriptor"],
                "commit_sha": manifest["source_provenance"]["commit_sha"],
                "configuration_version": manifest["configuration_version"],
                "schema_version": manifest["schema_version"],
                "compatible_schema_range": manifest["compatible_schema_range"],
                "fault_mode": manifest["fault_mode"],
                "notes": body.get("notes", ""),
                "created_by": sess["username"],
            }
        )
        store.record_audit(
            audit_id=f"aud-{uuid4().hex[:12]}",
            actor=sess["username"],
            role=sess["role"],
            action="register_artifact",
            target_id=saved["artifact_id"],
            outcome="PASS",
        )
        return JSONResponse(status_code=201, content=saved)

    @app.post("/api/deploy/preview")
    async def api_deploy_preview(request: Request):
        _require_auth(request)
        body = await request.json()
        return controller.preview_deploy(body.get("environment"), body.get("artifact_id"))

    @app.post("/api/deploy")
    async def api_deploy(request: Request):
        sess = _require_mutation(request, {"admin", "operator"})
        body = await request.json()
        env_name = body.get("environment")
        env_rec = store.get_environment(env_name)
        if not env_rec:
            raise ControllerError("environment_not_found", f"Unknown environment {env_name}", 404)
        if env_rec["requires_admin"] and sess["role"] != "admin":
            raise AuthError("forbidden", f"Admin role required to deploy to {env_name}", 403)
        rel, replayed = controller.submit_release(
            environment=env_name,
            artifact_id=body.get("artifact_id"),
            actor=sess["username"],
            idempotency_key=body.get("idempotency_key") or request.headers.get("idempotency-key"),
            expected_generation=body.get("expected_generation"),
            fault_override=body.get("fault_override"),
            pre_existing_record_id=body.get("pre_existing_record_id"),
            observation_seconds=float(body.get("observation_seconds", 0.05)),
        )
        store.record_audit(
            audit_id=f"aud-{uuid4().hex[:12]}",
            actor=sess["username"],
            role=sess["role"],
            action="deploy",
            environment=env_name,
            target_id=rel["release_id"],
            outcome=rel["status"],
        )
        return JSONResponse(status_code=200 if replayed else 201, content={"release": rel, "replayed": replayed})

    @app.post("/api/rollback/preview")
    async def api_rollback_preview(request: Request):
        _require_auth(request)
        body = await request.json()
        return controller.preview_rollback(body.get("environment"))

    @app.post("/api/rollback")
    async def api_rollback(request: Request):
        sess = _require_mutation(request, {"admin", "operator"})
        body = await request.json()
        env_name = body.get("environment")
        env_rec = store.get_environment(env_name)
        if not env_rec:
            raise ControllerError("environment_not_found", f"Unknown environment {env_name}", 404)
        if env_rec["requires_admin"] and sess["role"] != "admin":
            raise AuthError("forbidden", f"Admin role required to roll back {env_name}", 403)
        rel, replayed = controller.trigger_manual_rollback(
            environment=env_name,
            actor=sess["username"],
            idempotency_key=body.get("idempotency_key") or request.headers.get("idempotency-key"),
            expected_generation=body.get("expected_generation"),
            pre_existing_record_id=body.get("pre_existing_record_id"),
            reason=body.get("reason"),
        )
        store.record_audit(
            audit_id=f"aud-{uuid4().hex[:12]}",
            actor=sess["username"],
            role=sess["role"],
            action="rollback",
            environment=env_name,
            target_id=rel["release_id"],
            outcome=rel["status"],
        )
        return JSONResponse(status_code=200 if replayed else 201, content={"release": rel, "replayed": replayed})

    @app.get("/api/releases")
    async def api_releases(request: Request, environment: str | None = None, status: str | None = None, limit: int = 20, offset: int = 0):
        _require_auth(request)
        bounded_limit = max(1, min(100, int(limit)))
        bounded_offset = max(0, int(offset))
        result = store.list_releases(environment=environment, status=status, limit=bounded_limit, offset=bounded_offset)
        return {**result, "limit": bounded_limit, "offset": bounded_offset}

    @app.get("/api/releases/{release_id}")
    async def api_release_detail(release_id: str, request: Request):
        _require_auth(request)
        rel = store.get_release(release_id)
        if not rel:
            raise ControllerError("release_not_found", f"Unknown release {release_id}", 404)
        events = store.list_events(release_id)
        env_rec = store.get_environment(rel["environment"])
        adapter = controller.adapters.get(env_rec["target_type"]) if env_rec else None
        routed = adapter.read_routed_state(rel["environment"]) if adapter else {"routed": False}
        return {"release": rel, "events": events, "environment": env_rec, "routed_state": routed}

    @app.get("/api/releases/{release_id}/report")
    async def api_release_report(release_id: str, request: Request):
        _require_auth(request)
        rel = store.get_release(release_id)
        if not rel:
            raise ControllerError("release_not_found", f"Unknown release {release_id}", 404)
        events = store.list_events(release_id)
        env_rec = store.get_environment(rel["environment"])
        report = _sanitize_release_report(rel, events, env_rec)
        return Response(
            content=json.dumps(report, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{release_id}-report.json"'},
        )

    @app.get("/api/operations/summary")
    async def api_operations_summary(request: Request):
        _require_auth(request)
        all_rel = store.list_releases(limit=200, offset=0)["items"]
        deploy_times = [r["timings"]["deploy_seconds"] for r in all_rel if r["status"] == "SUCCEEDED" and "deploy_seconds" in r["timings"]]
        rec_times = [r["timings"]["recovery_verification_seconds"] for r in all_rel if r["status"] == "ROLLED_BACK" and "recovery_verification_seconds" in r["timings"]]
        succeeded_count = sum(1 for r in all_rel if r["status"] == "SUCCEEDED")
        rolled_back_count = sum(1 for r in all_rel if r["status"] == "ROLLED_BACK")
        failed_count = sum(1 for r in all_rel if r["status"] in {"FAILED", "RECOVERY_FAILED"})
        return {
            "cohort": "local_two_slot_control_plane",
            "total_releases": len(all_rel),
            "succeeded": succeeded_count,
            "rolled_back": rolled_back_count,
            "failed_or_recovery_failed": failed_count,
            "deploy_durations_seconds": deploy_times,
            "recovery_durations_seconds": rec_times,
            "leases": store.list_leases(),
            "audit_logs": store.list_audit_logs(limit=40),
            "reconciled_on_startup": app.state.reconciliation,
        }

    @app.post("/api/operations/backup")
    async def api_backup(request: Request):
        sess = _require_mutation(request, {"admin"})
        snapshot = store.export_backup()
        store.record_audit(
            audit_id=f"aud-{uuid4().hex[:12]}",
            actor=sess["username"],
            role=sess["role"],
            action="export_backup",
            outcome="PASS",
            details={"checksum": snapshot["checksum"]},
        )
        return snapshot

    @app.post("/api/operations/restore")
    async def api_restore(request: Request):
        sess = _require_mutation(request, {"admin"})
        body = await request.json()
        res = store.restore_backup(body)
        reconciled = controller.reconcile_all(actor=f"restore:{sess['username']}")
        store.record_audit(
            audit_id=f"aud-{uuid4().hex[:12]}",
            actor=sess["username"],
            role=sess["role"],
            action="restore_backup",
            outcome="PASS",
            details={**res, "reconciled": len(reconciled)},
        )
        return {"restored": res, "reconciled": reconciled}

    # --- Same-origin React SPA serving ---
    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def api_not_found(rest: str):
        return JSONResponse(status_code=404, content={"error": "not_found", "path": f"/api/{rest}"})

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if not dist_dir.exists():
            return JSONResponse(
                status_code=503,
                content={"error": "frontend_not_built", "message": "Run npm run build inside web/"},
            )
        clean = full_path.lstrip("/")
        if clean.startswith("assets/") or ("." in Path(clean).name and clean != "index.html"):
            candidate = (dist_dir / clean).resolve()
            if dist_dir.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            return JSONResponse(status_code=404, content={"error": "asset_not_found"})
        index = dist_dir / "index.html"
        if index.is_file():
            return FileResponse(index)
        return JSONResponse(status_code=404, content={"error": "index_not_found"})

    return app


def app():
    return create_platform_app()
