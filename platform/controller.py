"""Durable Release Controller with fenced leases, gates, verified rollback, and startup reconciliation."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from app.service import Store as AppStore
from app.smoke import run as run_smoke
from platform.adapters.base import FencingError, TargetAllowlistError
from platform.artifacts import (
    ArtifactValidationError,
    build_release_manifest,
    check_schema_compatibility,
)


class ControllerError(RuntimeError):
    def __init__(self, code, message, status_code=400, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class StaleReviewError(ControllerError):
    pass


class IdempotencyConflictError(ControllerError):
    pass


class LeaseConflictError(ControllerError):
    pass


class SimulatedCrashError(RuntimeError):
    """Test-only exception to simulate process crash immediately after route switch."""


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _probe_json(url, timeout=2.0):
    req = Request(url, headers={"Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        return resp.status, json.load(resp)


class ReleaseController:
    """Coordinates durable release state transitions, gates, rollback verification, and reconciliation."""

    def __init__(self, store, adapters_by_target_type):
        self.store = store
        self.adapters = adapters_by_target_type

    def _adapter_for(self, env_rec):
        adapter = self.adapters.get(env_rec["target_type"])
        if not adapter:
            raise ControllerError("unsupported_target", f"No adapter for {env_rec['target_type']}", 500)
        return adapter

    def _transition(self, release_id, from_status, to_status, *, gate_name=None, outcome=None, reason=None, routed_digest=None, details=None):
        self.store.update_release(release_id, status=to_status)
        self.store.append_event(
            event_id=f"evt-{uuid4().hex[:12]}",
            release_id=release_id,
            from_status=from_status,
            to_status=to_status,
            gate_name=gate_name,
            outcome=outcome,
            reason=reason,
            routed_digest=routed_digest,
            details=details,
        )

    def _live_app_schema_version(self, env_rec, adapter):
        if hasattr(adapter, "runner") and hasattr(adapter.runner, "get_app_db_url"):
            db_url = adapter.runner.get_app_db_url(env_rec["name"])
            app_store = AppStore(db_url)
            ver = app_store.current_schema_version()
            return ver if ver and ver > 0 else 2
        return env_rec.get("current_schema_version") or 2

    def _seed_or_verify_pre_existing(self, env_rec, external_url, smoke_timeout):
        if not external_url:
            return None
        try:
            res = run_smoke(external_url, timeout=smoke_timeout)
            return res.get("request_id")
        except Exception:
            return None

    def preview_deploy(self, environment, artifact_id):
        env_rec = self.store.get_environment(environment)
        if not env_rec:
            raise ControllerError("environment_not_found", f"Unknown environment {environment}", 404)
        art = self.store.get_artifact(artifact_id)
        if not art:
            raise ControllerError("artifact_not_found", f"Unknown artifact {artifact_id}", 404)

        adapter = self._adapter_for(env_rec)
        live_schema = self._live_app_schema_version(env_rec, adapter)
        compatible, compat_reason = check_schema_compatibility(art["compatible_schema_range"], live_schema)
        routed = adapter.read_routed_state(environment)
        current_art = (
            self.store.get_artifact(env_rec["current_artifact_id"])
            if env_rec.get("current_artifact_id")
            else None
        )
        return {
            "environment": {**env_rec, "environment": env_rec["name"]},
            "current": {
                "release_id": env_rec["current_release_id"],
                "artifact_id": env_rec["current_artifact_id"],
                "display_name": current_art["display_name"] if current_art else None,
                "image_digest": env_rec["current_digest"],
                "configuration_version": env_rec["current_config_version"],
                "schema_version": env_rec["current_schema_version"],
                "routed_digest": routed.get("routed_digest"),
                "routed_slot": routed.get("routed_slot"),
            },
            "proposed": {
                "artifact_id": art["artifact_id"],
                "display_name": art["display_name"],
                "image_digest": art["image_digest"],
                "image_tag_display": art["image_tag_display"],
                "configuration_version": art["configuration_version"],
                "schema_version": art["schema_version"],
                "compatible_schema_range": art["compatible_schema_range"],
                "fault_mode": art["fault_mode"],
            },
            "last_good": {
                "release_id": env_rec["last_good_release_id"],
                "artifact_id": env_rec["last_good_artifact_id"],
                "image_digest": env_rec["last_good_digest"],
                "configuration_version": env_rec["last_good_config_version"],
                "schema_version": env_rec["last_good_schema_version"],
            },
            "schema_compatible": compatible,
            "schema_compatibility_reason": compat_reason,
            "live_database_schema_version": live_schema,
            "expected_generation": env_rec["generation"],
            "gates_planned": [
                "artifact_and_policy_validation",
                "deployment_stability",
                "readiness_probe",
                "candidate_business_smoke",
                "fenced_route_switch",
                "external_revision_and_business_smoke",
                "observation_interval",
            ],
        }

    def preview_rollback(self, environment):
        env_rec = self.store.get_environment(environment)
        if not env_rec:
            raise ControllerError("environment_not_found", f"Unknown environment {environment}", 404)
        adapter = self._adapter_for(env_rec)
        routed = adapter.read_routed_state(environment)
        target_art = self.store.get_artifact(env_rec["last_good_artifact_id"]) if env_rec["last_good_artifact_id"] else None
        live_schema = self._live_app_schema_version(env_rec, adapter)
        if target_art:
            compat, reason = check_schema_compatibility(target_art["compatible_schema_range"], live_schema)
        else:
            compat, reason = False, "no_previous_known_good"
        return {
            "environment": {**env_rec, "environment": env_rec["name"]},
            "routed_state": routed,
            "target": target_art,
            "target_release_id": env_rec["last_good_release_id"],
            "current_release_id": env_rec["current_release_id"],
            "already_at_target": bool(
                env_rec["last_good_release_id"]
                and env_rec["current_release_id"] == env_rec["last_good_release_id"]
            ),
            "schema_compatible": compat,
            "compatibility_reason": reason,
            "expected_generation": env_rec["generation"],
            "checked_at": _utc_now(),
        }

    def submit_release(
        self,
        *,
        environment,
        artifact_id,
        actor,
        idempotency_key=None,
        expected_generation=None,
        fault_override=None,
        pre_existing_record_id=None,
        observation_seconds=0.05,
        smoke_timeout=2.0,
        test_hooks=None,
    ):
        hooks = test_hooks or {}
        env_rec = self.store.get_environment(environment)
        if not env_rec:
            raise ControllerError("environment_not_found", f"Unknown environment {environment}", 404)
        art = self.store.get_artifact(artifact_id)
        if not art:
            raise ControllerError("artifact_not_found", f"Unknown artifact {artifact_id}", 404)

        payload_hash = hashlib.sha256(
            json.dumps(
                {"action": "deploy", "environment": environment, "artifact_id": artifact_id, "fault_override": fault_override},
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()

        if idempotency_key:
            existing = self.store.get_release_by_idempotency(environment, idempotency_key)
            if existing:
                if existing["request_payload_hash"] != payload_hash:
                    raise IdempotencyConflictError(
                        "idempotency_conflict",
                        "Idempotency key already used for a different deployment target",
                        status_code=409,
                    )
                return existing, True

        if expected_generation is not None and int(expected_generation) != int(env_rec["generation"]):
            raise StaleReviewError(
                "stale_deployment_review",
                f"Environment {environment} advanced from generation {expected_generation} to {env_rec['generation']}. Refresh review before deploying.",
                status_code=409,
                details={
                    "expected_generation": int(expected_generation),
                    "current_generation": int(env_rec["generation"]),
                    "current_release_id": env_rec["current_release_id"],
                    "current_digest": env_rec["current_digest"],
                },
            )

        lease_token = f"lease-{uuid4().hex[:12]}"
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        lease = self.store.acquire_lease(environment, lease_token, actor, expires_at)
        if not lease:
            raise LeaseConflictError(
                "environment_locked",
                f"Another rollout holds an active lease on {environment}",
                status_code=409,
            )

        release_id = f"rel-{uuid4().hex[:12]}"
        manifest = build_release_manifest(
            release_id=release_id,
            artifact_id=art["artifact_id"],
            display_name=art["display_name"],
            image_digest=art["image_digest"],
            digest_source=art["digest_source"],
            image_tag_display=art.get("image_tag_display"),
            image_config_id=art.get("image_config_id"),
            oci_descriptor=art.get("oci_descriptor"),
            commit_sha=art.get("commit_sha"),
            configuration_version=art["configuration_version"],
            schema_version=art["schema_version"],
            compatible_schema_range=art["compatible_schema_range"],
            environment=environment,
            previous_known_good=env_rec["last_good_release_id"],
            fault_mode=fault_override if fault_override is not None else art.get("fault_mode", "none"),
            disposable_target=env_rec["disposable"],
        )

        self.store.create_release(
            {
                "release_id": release_id,
                "environment": environment,
                "action": "deploy",
                "idempotency_key": idempotency_key,
                "request_payload_hash": payload_hash,
                "requested_by": actor,
                "artifact_id": art["artifact_id"],
                "target_digest": art["image_digest"],
                "target_config_version": art["configuration_version"],
                "target_schema_version": art["schema_version"],
                "previous_release_id": env_rec["last_good_release_id"],
                "previous_digest": env_rec["last_good_digest"],
                "previous_config_version": env_rec["last_good_config_version"],
                "previous_schema_version": env_rec["last_good_schema_version"],
                "expected_generation": expected_generation,
                "lease_token": lease_token,
                "lease_generation": lease["generation"],
                "status": "REQUESTED",
                "pre_existing_record_id": pre_existing_record_id,
                "manifest": manifest,
            }
        )
        self.store.append_event(
            event_id=f"evt-{uuid4().hex[:12]}",
            release_id=release_id,
            from_status=None,
            to_status="REQUESTED",
            gate_name="request_accepted",
            outcome="PASS",
            details={"artifact_id": art["artifact_id"], "lease_generation": lease["generation"]},
        )
        self.store.update_environment(
            environment,
            latest_attempt_release_id=release_id,
            latest_attempt_status="REQUESTED",
        )

        return self._execute_release(
            release_id=release_id,
            env_rec=env_rec,
            art=art,
            lease=lease,
            fault_override=fault_override,
            pre_existing_record_id=pre_existing_record_id,
            observation_seconds=observation_seconds,
            smoke_timeout=smoke_timeout,
            hooks=hooks,
        ), False

    def _execute_release(
        self,
        *,
        release_id,
        env_rec,
        art,
        lease,
        fault_override,
        pre_existing_record_id,
        observation_seconds,
        smoke_timeout,
        hooks,
    ):
        environment = env_rec["name"]
        adapter = self._adapter_for(env_rec)
        t_start = time.monotonic()
        gates = []
        logs = []
        timings = {}
        current_status = "REQUESTED"
        failed_gate = None
        failure_reason = None
        smoke_record_id = None
        candidate_handle = None
        switched_route = False

        def add_log(msg):
            logs.append({"ts": _utc_now(), "message": msg})

        def record_gate(name, ok, detail, duration_ms=0.0):
            gates.append({"gate": name, "status": "PASS" if ok else "FAIL", "detail": detail, "duration_ms": round(duration_ms, 2)})

        try:
            # --- VALIDATING ---
            self._transition(release_id, current_status, "VALIDATING", gate_name="artifact_and_policy_validation")
            current_status = "VALIDATING"
            g_t0 = time.monotonic()
            live_schema = self._live_app_schema_version(env_rec, adapter)
            compat, compat_reason = check_schema_compatibility(art["compatible_schema_range"], live_schema)
            if not compat:
                record_gate("artifact_and_policy_validation", False, compat_reason, (time.monotonic() - g_t0) * 1000)
                failed_gate = "artifact_and_policy_validation"
                failure_reason = compat_reason
                raise ControllerError("schema_incompatible", compat_reason)

            # Capture a pre-existing record on the active route before changing anything if none supplied.
            if not pre_existing_record_id and env_rec["external_url"] and env_rec["current_release_id"]:
                pre_existing_record_id = self._seed_or_verify_pre_existing(env_rec, env_rec["external_url"], smoke_timeout)
                if pre_existing_record_id:
                    self.store.update_release(release_id, pre_existing_record_id=pre_existing_record_id)
                    add_log(f"Verified pre-existing durable record {pre_existing_record_id} on current route")

            record_gate("artifact_and_policy_validation", True, "Immutable digest and schema range validated", (time.monotonic() - g_t0) * 1000)
            add_log(f"Validated manifest for {art['artifact_id']} ({art['image_digest'][:19]}...)")

            # --- DEPLOYING ---
            self._transition(release_id, current_status, "DEPLOYING", gate_name="deployment_stability")
            current_status = "DEPLOYING"
            g_t0 = time.monotonic()
            try:
                candidate_handle = adapter.deploy_candidate(
                    environment,
                    art,
                    lease["lease_token"],
                    lease["generation"],
                    fault_override=fault_override,
                )
            except FencingError:
                raise
            except (RuntimeError, TargetAllowlistError) as exc:
                record_gate("deployment_stability", False, f"Candidate startup failed: {exc}", (time.monotonic() - g_t0) * 1000)
                failed_gate = "deployment_stability"
                failure_reason = str(exc)
                add_log(f"Candidate startup failed: {exc}")
                raise ControllerError("startup_failed", str(exc))

            # Verify candidate /live
            live_status, _ = _probe_json(candidate_handle["candidate_url"] + "/live", timeout=smoke_timeout)
            if live_status != 200:
                record_gate("deployment_stability", False, f"/live returned {live_status}", (time.monotonic() - g_t0) * 1000)
                failed_gate = "deployment_stability"
                failure_reason = f"liveness_status_{live_status}"
                raise ControllerError("liveness_failed", failure_reason)
            record_gate("deployment_stability", True, f"Candidate slot {candidate_handle['slot']} is alive", (time.monotonic() - g_t0) * 1000)
            add_log(f"Candidate slot {candidate_handle['slot']} passed liveness on {candidate_handle['candidate_url']}")

            # --- VERIFYING ---
            self._transition(release_id, current_status, "VERIFYING", gate_name="readiness_probe")
            current_status = "VERIFYING"

            # Gate 1: Readiness
            g_t0 = time.monotonic()
            try:
                r_status, r_body = _probe_json(candidate_handle["candidate_url"] + "/ready", timeout=smoke_timeout)
                if r_status != 200 or r_body.get("status") != "ready":
                    raise RuntimeError(r_body.get("reason", f"status_{r_status}"))
                record_gate("readiness_probe", True, "Candidate /ready returned 200 ready", (time.monotonic() - g_t0) * 1000)
                add_log("Candidate readiness probe passed")
            except Exception as exc:
                detail = str(exc)
                record_gate("readiness_probe", False, f"Readiness probe failed: {detail}", (time.monotonic() - g_t0) * 1000)
                failed_gate = "readiness_probe"
                failure_reason = detail
                add_log(f"Readiness probe failed: {detail}")
                raise ControllerError("readiness_failed", detail)

            # Gate 2: Candidate business smoke (before route switch!) unless hook forces post-switch test
            if not hooks.get("skip_pre_switch_smoke"):
                g_t0 = time.monotonic()
                try:
                    smoke_res = run_smoke(
                        candidate_handle["candidate_url"],
                        timeout=smoke_timeout,
                        expected_digest=art["image_digest"],
                        expected_config=art["configuration_version"],
                        pre_existing_id=pre_existing_record_id,
                    )
                    smoke_record_id = smoke_res["request_id"]
                    record_gate("candidate_business_smoke", True, f"Synthetic record {smoke_record_id} created and verified", (time.monotonic() - g_t0) * 1000)
                    add_log(f"Candidate business smoke passed (synthetic id={smoke_record_id})")
                except Exception as exc:
                    detail = f"{type(exc).__name__}: {exc}"
                    record_gate("candidate_business_smoke", False, detail, (time.monotonic() - g_t0) * 1000)
                    failed_gate = "business_smoke_test"
                    failure_reason = detail
                    add_log(f"Candidate business smoke failed while liveness/readiness were green: {detail}")
                    raise ControllerError("business_smoke_failed", detail)

            if hooks.get("before_switch"):
                hooks["before_switch"](lease, candidate_handle)

            # Gate 3: Fenced route switch
            g_t0 = time.monotonic()
            switch_res = adapter.switch_route(environment, candidate_handle, lease["lease_token"], lease["generation"])
            switched_route = True
            self.store.update_release(
                release_id,
                routed_digest=art["image_digest"],
                routed_slot=switch_res.get("routed_slot"),
            )
            record_gate("fenced_route_switch", True, f"Switched external route to slot {switch_res.get('routed_slot')}", (time.monotonic() - g_t0) * 1000)
            add_log(f"Switched external route to {switch_res.get('routed_slot')} (gen={lease['generation']})")

            if hooks.get("crash_after_switch"):
                # Leave release in VERIFYING and leave lease intact to simulate abrupt worker kill!
                self.store.update_release(release_id, gates=gates, logs=logs)
                raise SimulatedCrashError("Simulated controller crash immediately after route switch")

            # Gate 4: External route revision & business verification
            g_t0 = time.monotonic()
            ext_url = switch_res["external_url"]
            try:
                ext_smoke = run_smoke(
                    ext_url,
                    timeout=smoke_timeout,
                    expected_digest=art["image_digest"],
                    expected_config=art["configuration_version"],
                    pre_existing_id=pre_existing_record_id,
                )
                smoke_record_id = ext_smoke["request_id"]
                record_gate("external_business_smoke", True, f"External route confirmed {art['image_digest'][:19]}... and record {smoke_record_id}", (time.monotonic() - g_t0) * 1000)
                add_log(f"External business smoke verified routed digest and synthetic transaction {smoke_record_id}")
            except Exception as exc:
                detail = f"{type(exc).__name__}: {exc}"
                record_gate("external_business_smoke", False, detail, (time.monotonic() - g_t0) * 1000)
                failed_gate = "business_smoke_test"
                failure_reason = detail
                add_log(f"External route business smoke failed: {detail}")
                raise ControllerError("external_business_failed", detail)

            # Gate 5: Observation interval
            g_t0 = time.monotonic()
            if observation_seconds > 0:
                time.sleep(observation_seconds)
            obs_status, obs_ver = _probe_json(ext_url + "/version", timeout=smoke_timeout)
            if obs_status != 200 or obs_ver.get("image_digest") != art["image_digest"]:
                record_gate("observation_interval", False, "Routed revision drifted during observation", (time.monotonic() - g_t0) * 1000)
                failed_gate = "observation_interval"
                failure_reason = "routed_revision_drift"
                raise ControllerError("observation_failed", "routed_revision_drift")
            record_gate("observation_interval", True, f"Stable for {observation_seconds}s observation interval", (time.monotonic() - g_t0) * 1000)

            timings["deploy_seconds"] = round(time.monotonic() - t_start, 3)
            timings["total_seconds"] = timings["deploy_seconds"]
            self.store.update_release(
                release_id,
                routed_digest=art["image_digest"],
                routed_slot=switch_res.get("routed_slot"),
                smoke_record_id=smoke_record_id,
                timings=timings,
                gates=gates,
                logs=logs,
                finished_at=_utc_now(),
            )
            self._transition(
                release_id,
                current_status,
                "SUCCEEDED",
                gate_name="release_succeeded",
                outcome="PASS",
                routed_digest=art["image_digest"],
            )
            self.store.update_environment(
                environment,
                generation=int(env_rec["generation"]) + 1,
                current_release_id=release_id,
                current_artifact_id=art["artifact_id"],
                current_digest=art["image_digest"],
                current_config_version=art["configuration_version"],
                current_schema_version=art["schema_version"],
                last_good_release_id=release_id,
                last_good_artifact_id=art["artifact_id"],
                last_good_digest=art["image_digest"],
                last_good_config_version=art["configuration_version"],
                last_good_schema_version=art["schema_version"],
                latest_attempt_release_id=release_id,
                latest_attempt_status="SUCCEEDED",
                business_gate_status="PASS",
                routed_slot=switch_res.get("routed_slot"),
                external_url=ext_url,
            )
            self.store.release_lease(environment, lease["lease_token"])
            return self.store.get_release(release_id)

        except SimulatedCrashError:
            raise
        except FencingError as exc:
            detect_elapsed = round(time.monotonic() - t_start, 3)
            timings["deploy_seconds"] = detect_elapsed
            timings["total_seconds"] = detect_elapsed
            routed = adapter.read_routed_state(environment)
            record_gate("fenced_route_switch", False, f"Stale lease fenced: {exc}", 0.0)
            add_log(f"Stale worker fenced without mutating external route: {exc}")
            self.store.update_release(
                release_id,
                failed_gate="fenced_route_switch",
                failure_reason=str(exc),
                routed_digest=routed.get("routed_digest"),
                routed_slot=routed.get("routed_slot"),
                rollback_reason="fenced_stale_worker_no_mutation",
                recovery_verified=False,
                timings=timings,
                gates=gates,
                logs=logs,
                finished_at=_utc_now(),
            )
            self._transition(
                release_id,
                current_status,
                "FAILED",
                gate_name="fenced_route_switch",
                outcome="FAIL",
                reason=str(exc),
                routed_digest=routed.get("routed_digest"),
            )
            return self.store.get_release(release_id)
        except Exception as exc:
            if not failed_gate:
                failed_gate = "controller_execution"
                failure_reason = str(exc)
            detect_elapsed = round(time.monotonic() - t_start, 3)
            timings["deploy_seconds"] = detect_elapsed
            timings["detection_delay_seconds"] = detect_elapsed

            self.store.update_release(
                release_id,
                failed_gate=failed_gate,
                failure_reason=failure_reason,
                timings=timings,
                gates=gates,
                logs=logs,
            )
            self._transition(
                release_id,
                current_status,
                "FAILED",
                gate_name=failed_gate,
                outcome="FAIL",
                reason=failure_reason,
            )
            current_status = "FAILED"

            # Attempt bounded rollback only if a previous known-good exists & is schema-compatible!
            prev_art_id = env_rec.get("last_good_artifact_id")
            prev_rel_id = env_rec.get("last_good_release_id")
            if not prev_art_id or not prev_rel_id:
                timings["total_seconds"] = round(time.monotonic() - t_start, 3)
                self.store.update_release(
                    release_id,
                    rollback_reason="no_previous_known_good",
                    recovery_verified=False,
                    timings=timings,
                    gates=gates,
                    logs=logs,
                    finished_at=_utc_now(),
                )
                self.store.update_environment(
                    environment,
                    latest_attempt_release_id=release_id,
                    latest_attempt_status="FAILED",
                    business_gate_status="FAIL",
                )
                self.store.release_lease(environment, lease["lease_token"])
                return self.store.get_release(release_id)

            prev_art = self.store.get_artifact(prev_art_id)
            live_schema = self._live_app_schema_version(env_rec, adapter)
            rb_compat, rb_compat_reason = check_schema_compatibility(prev_art["compatible_schema_range"], live_schema)
            if not rb_compat:
                timings["total_seconds"] = round(time.monotonic() - t_start, 3)
                msg = f"incompatible_schema_for_rollback:{rb_compat_reason}"
                add_log(f"Unsafe automatic rollback rejected: {msg}")
                self.store.update_release(
                    release_id,
                    recovery_target_release_id=prev_rel_id,
                    rollback_reason=msg,
                    recovery_verified=False,
                    timings=timings,
                    gates=gates,
                    logs=logs,
                    finished_at=_utc_now(),
                )
                self.store.update_environment(
                    environment,
                    latest_attempt_release_id=release_id,
                    latest_attempt_status="FAILED",
                    business_gate_status="FAIL",
                )
                self.store.release_lease(environment, lease["lease_token"])
                return self.store.get_release(release_id)

            # Perform verified rollback
            self._transition(
                release_id,
                "FAILED",
                "ROLLING_BACK",
                gate_name="automatic_rollback",
                details={"target_release_id": prev_rel_id, "target_digest": prev_art["image_digest"]},
            )
            rec_t0 = time.monotonic()
            try:
                rb_fault = hooks.get("rollback_fault_override")
                if not switched_route:
                    # Candidate failed before switching route: previous slot might already be active!
                    routed = adapter.read_routed_state(environment)
                    if routed.get("routed") and routed.get("routed_digest") == prev_art["image_digest"] and not rb_fault:
                        ext_url = routed["external_url"]
                        routed_slot = routed.get("routed_slot")
                    else:
                        rb_res = adapter.rollback_to_previous(
                            environment, prev_art, lease["lease_token"], lease["generation"], fault_override=rb_fault
                        )
                        ext_url = rb_res["external_url"]
                        routed_slot = rb_res.get("routed_slot")
                else:
                    rb_res = adapter.rollback_to_previous(
                        environment, prev_art, lease["lease_token"], lease["generation"], fault_override=rb_fault
                    )
                    ext_url = rb_res["external_url"]
                    routed_slot = rb_res.get("routed_slot")

                rb_smoke = run_smoke(
                    ext_url,
                    timeout=smoke_timeout,
                    expected_digest=prev_art["image_digest"],
                    expected_config=prev_art["configuration_version"],
                    pre_existing_id=pre_existing_record_id,
                )
                rec_elapsed = round(time.monotonic() - rec_t0, 3)
                timings["recovery_verification_seconds"] = rec_elapsed
                timings["total_seconds"] = round(time.monotonic() - t_start, 3)
                record_gate(
                    "rollback_verification",
                    True,
                    f"Verified {prev_art['image_digest'][:19]}... serving externally and record {rb_smoke['request_id']} passed",
                    rec_elapsed * 1000,
                )
                add_log(f"Rollback verified to {prev_rel_id} ({prev_art['image_digest'][:19]}...)")
                self.store.update_release(
                    release_id,
                    routed_digest=prev_art["image_digest"],
                    routed_slot=routed_slot,
                    recovery_target_release_id=prev_rel_id,
                    recovery_verified=True,
                    rollback_reason=f"Auto-recovered after {failed_gate}",
                    smoke_record_id=rb_smoke["request_id"],
                    timings=timings,
                    gates=gates,
                    logs=logs,
                    finished_at=_utc_now(),
                )
                self._transition(
                    release_id,
                    "ROLLING_BACK",
                    "ROLLED_BACK",
                    gate_name="rollback_verification",
                    outcome="PASS",
                    routed_digest=prev_art["image_digest"],
                )
                self.store.update_environment(
                    environment,
                    generation=int(env_rec["generation"]) + 1,
                    current_release_id=prev_rel_id,
                    current_artifact_id=prev_art["artifact_id"],
                    current_digest=prev_art["image_digest"],
                    current_config_version=prev_art["configuration_version"],
                    current_schema_version=prev_art["schema_version"],
                    latest_attempt_release_id=release_id,
                    latest_attempt_status="ROLLED_BACK",
                    business_gate_status="PASS",
                    routed_slot=routed_slot,
                    external_url=ext_url,
                )
            except Exception as rb_exc:
                rec_elapsed = round(time.monotonic() - rec_t0, 3)
                timings["recovery_verification_seconds"] = rec_elapsed
                timings["total_seconds"] = round(time.monotonic() - t_start, 3)
                detail = f"{type(rb_exc).__name__}: {rb_exc}"
                record_gate("rollback_verification", False, f"Recovery failed: {detail}", rec_elapsed * 1000)
                add_log(f"Recovery FAILED: {detail}")
                self.store.update_release(
                    release_id,
                    recovery_target_release_id=prev_rel_id,
                    recovery_verified=False,
                    rollback_reason=f"recovery_verification_failed: {detail}",
                    timings=timings,
                    gates=gates,
                    logs=logs,
                    finished_at=_utc_now(),
                )
                self._transition(
                    release_id,
                    "ROLLING_BACK",
                    "RECOVERY_FAILED",
                    gate_name="rollback_verification",
                    outcome="FAIL",
                    reason=detail,
                )
                self.store.update_environment(
                    environment,
                    latest_attempt_release_id=release_id,
                    latest_attempt_status="RECOVERY_FAILED",
                    business_gate_status="FAIL",
                )
            finally:
                self.store.release_lease(environment, lease["lease_token"])
            return self.store.get_release(release_id)

    def trigger_manual_rollback(
        self,
        *,
        environment,
        actor,
        idempotency_key=None,
        expected_generation=None,
        pre_existing_record_id=None,
        reason=None,
        smoke_timeout=2.0,
        test_hooks=None,
    ):
        hooks = test_hooks or {}
        env_rec = self.store.get_environment(environment)
        if not env_rec:
            raise ControllerError("environment_not_found", f"Unknown environment {environment}", 404)
        if not env_rec["last_good_artifact_id"] or not env_rec["last_good_release_id"]:
            raise ControllerError("no_previous_known_good", "No previous known-good release to roll back to", 409)
        if expected_generation is not None and int(expected_generation) != int(env_rec["generation"]):
            raise StaleReviewError(
                "stale_rollback_review",
                f"Environment {environment} generation changed from {expected_generation} to {env_rec['generation']}",
                status_code=409,
                details={
                    "expected_generation": int(expected_generation),
                    "current_generation": int(env_rec["generation"]),
                    "current_release_id": env_rec["current_release_id"],
                },
            )

        target_art = self.store.get_artifact(env_rec["last_good_artifact_id"])
        adapter = self._adapter_for(env_rec)
        live_schema = self._live_app_schema_version(env_rec, adapter)
        compat, compat_reason = check_schema_compatibility(target_art["compatible_schema_range"], live_schema)
        if not compat:
            raise ControllerError("incompatible_schema_rollback", f"Rollback rejected: {compat_reason}", 409)

        payload_hash = hashlib.sha256(
            json.dumps({"action": "rollback", "environment": environment, "target_release": env_rec["last_good_release_id"]}, sort_keys=True).encode("utf-8")
        ).hexdigest()
        if idempotency_key:
            existing = self.store.get_release_by_idempotency(environment, idempotency_key)
            if existing:
                if existing["request_payload_hash"] != payload_hash:
                    raise IdempotencyConflictError("idempotency_conflict", "Idempotency key mismatch", 409)
                return existing, True

        lease_token = f"lease-{uuid4().hex[:12]}"
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        lease = self.store.acquire_lease(environment, lease_token, actor, expires_at)
        if not lease:
            raise LeaseConflictError("environment_locked", f"Another rollout holds an active lease on {environment}", 409)

        release_id = f"rel-{uuid4().hex[:12]}"
        self.store.create_release(
            {
                "release_id": release_id,
                "environment": environment,
                "action": "rollback",
                "idempotency_key": idempotency_key,
                "request_payload_hash": payload_hash,
                "requested_by": actor,
                "artifact_id": target_art["artifact_id"],
                "target_digest": target_art["image_digest"],
                "target_config_version": target_art["configuration_version"],
                "target_schema_version": target_art["schema_version"],
                "previous_release_id": env_rec["current_release_id"],
                "previous_digest": env_rec["current_digest"],
                "previous_config_version": env_rec["current_config_version"],
                "previous_schema_version": env_rec["current_schema_version"],
                "expected_generation": expected_generation,
                "lease_token": lease_token,
                "lease_generation": lease["generation"],
                "status": "ROLLING_BACK",
                "pre_existing_record_id": pre_existing_record_id,
            }
        )
        self.store.append_event(
            event_id=f"evt-{uuid4().hex[:12]}",
            release_id=release_id,
            from_status=None,
            to_status="ROLLING_BACK",
            gate_name="manual_rollback_requested",
            details={"target_release_id": env_rec["last_good_release_id"]},
        )

        t0 = time.monotonic()
        gates = []
        logs = []
        try:
            rb_res = adapter.rollback_to_previous(
                environment,
                target_art,
                lease["lease_token"],
                lease["generation"],
                fault_override=hooks.get("rollback_fault_override"),
            )
            rb_smoke = run_smoke(
                rb_res["external_url"],
                timeout=smoke_timeout,
                expected_digest=target_art["image_digest"],
                expected_config=target_art["configuration_version"],
                pre_existing_id=pre_existing_record_id,
            )
            elapsed = round(time.monotonic() - t0, 3)
            gates.append({"gate": "rollback_verification", "status": "PASS", "detail": f"Verified {target_art['image_digest'][:19]}...", "duration_ms": round(elapsed * 1000, 2)})
            logs.append({"ts": _utc_now(), "message": f"Manual rollback verified to {env_rec['last_good_release_id']}"})
            resolved_reason = (reason or "").strip()[:200] or "Operator-triggered verified rollback"
            self.store.update_release(
                release_id,
                routed_digest=target_art["image_digest"],
                routed_slot=rb_res.get("routed_slot"),
                recovery_target_release_id=env_rec["last_good_release_id"],
                recovery_verified=True,
                rollback_reason=resolved_reason,
                smoke_record_id=rb_smoke["request_id"],
                timings={"recovery_verification_seconds": elapsed, "total_seconds": elapsed},
                gates=gates,
                logs=logs,
                finished_at=_utc_now(),
            )
            self._transition(release_id, "ROLLING_BACK", "ROLLED_BACK", gate_name="rollback_verification", outcome="PASS", routed_digest=target_art["image_digest"])
            self.store.update_environment(
                environment,
                generation=int(env_rec["generation"]) + 1,
                current_release_id=env_rec["last_good_release_id"],
                current_artifact_id=target_art["artifact_id"],
                current_digest=target_art["image_digest"],
                current_config_version=target_art["configuration_version"],
                current_schema_version=target_art["schema_version"],
                latest_attempt_release_id=release_id,
                latest_attempt_status="ROLLED_BACK",
                business_gate_status="PASS",
                routed_slot=rb_res.get("routed_slot"),
                external_url=rb_res["external_url"],
            )
        except Exception as exc:
            elapsed = round(time.monotonic() - t0, 3)
            detail = f"{type(exc).__name__}: {exc}"
            gates.append({"gate": "rollback_verification", "status": "FAIL", "detail": detail, "duration_ms": round(elapsed * 1000, 2)})
            logs.append({"ts": _utc_now(), "message": f"Manual rollback failed: {detail}"})
            self.store.update_release(
                release_id,
                recovery_target_release_id=env_rec["last_good_release_id"],
                recovery_verified=False,
                rollback_reason=f"manual_rollback_failed: {detail}",
                timings={"recovery_verification_seconds": elapsed, "total_seconds": elapsed},
                gates=gates,
                logs=logs,
                finished_at=_utc_now(),
            )
            self._transition(release_id, "ROLLING_BACK", "RECOVERY_FAILED", gate_name="rollback_verification", outcome="FAIL", reason=detail)
            self.store.update_environment(
                environment,
                latest_attempt_release_id=release_id,
                latest_attempt_status="RECOVERY_FAILED",
                business_gate_status="FAIL",
            )
        finally:
            self.store.release_lease(environment, lease["lease_token"])
        return self.store.get_release(release_id), False

    def reconcile_all(self, actor="controller-startup"):
        """Read-only reconciliation on startup/restore: never initiates a duplicate rollout."""
        reports = []
        for env_rec in self.store.list_environments():
            adapter = self.adapters.get(env_rec["target_type"])
            routed = adapter.read_routed_state(env_rec["name"]) if adapter else {"routed": False}
            inflight = self.store.list_inflight_releases(env_rec["name"])
            for rel in inflight:
                routed_digest = routed.get("routed_digest")
                if routed.get("routed") and routed_digest == rel["target_digest"]:
                    # External switch already occurred before crash: verify external route without redeploying!
                    ext_ok = False
                    try:
                        run_smoke(
                            routed["external_url"],
                            timeout=2.0,
                            expected_digest=rel["target_digest"],
                            expected_config=rel["target_config_version"],
                        )
                        ext_ok = True
                    except Exception:
                        ext_ok = False
                    terminal = "SUCCEEDED" if (rel["action"] == "deploy" and ext_ok) else ("ROLLED_BACK" if rel["action"] == "rollback" and ext_ok else "FAILED")
                    self.store.update_release(
                        rel["release_id"],
                        routed_digest=routed_digest,
                        routed_slot=routed.get("routed_slot"),
                        recovery_verified=(terminal == "ROLLED_BACK"),
                        failure_reason=None if ext_ok else "reconciled_external_smoke_failed",
                        finished_at=_utc_now(),
                    )
                    self._transition(
                        rel["release_id"],
                        rel["status"],
                        terminal,
                        gate_name="startup_reconciliation",
                        outcome="PASS" if ext_ok else "FAIL",
                        routed_digest=routed_digest,
                        details={"reconciled_by": actor},
                    )
                    if ext_ok:
                        self.store.update_environment(
                            env_rec["name"],
                            generation=int(env_rec["generation"]) + 1,
                            current_release_id=rel["release_id"],
                            current_artifact_id=rel["artifact_id"],
                            current_digest=rel["target_digest"],
                            current_config_version=rel["target_config_version"],
                            current_schema_version=rel["target_schema_version"],
                            last_good_release_id=rel["release_id"] if rel["action"] == "deploy" else env_rec["last_good_release_id"],
                            last_good_artifact_id=rel["artifact_id"] if rel["action"] == "deploy" else env_rec["last_good_artifact_id"],
                            last_good_digest=rel["target_digest"] if rel["action"] == "deploy" else env_rec["last_good_digest"],
                            last_good_config_version=rel["target_config_version"] if rel["action"] == "deploy" else env_rec["last_good_config_version"],
                            last_good_schema_version=rel["target_schema_version"] if rel["action"] == "deploy" else env_rec["last_good_schema_version"],
                            latest_attempt_release_id=rel["release_id"],
                            latest_attempt_status=terminal,
                            business_gate_status="PASS",
                            routed_slot=routed.get("routed_slot"),
                        )
                    reports.append({"environment": env_rec["name"], "release_id": rel["release_id"], "reconciled_to": terminal, "routed_digest": routed_digest})
                else:
                    self.store.update_release(
                        rel["release_id"],
                        failure_reason="interrupted_before_route_switch",
                        routed_digest=routed_digest,
                        routed_slot=routed.get("routed_slot"),
                        finished_at=_utc_now(),
                    )
                    self._transition(
                        rel["release_id"],
                        rel["status"],
                        "FAILED",
                        gate_name="startup_reconciliation",
                        outcome="FAIL",
                        reason="interrupted_before_route_switch",
                        routed_digest=routed_digest,
                    )
                    self.store.update_environment(
                        env_rec["name"],
                        latest_attempt_release_id=rel["release_id"],
                        latest_attempt_status="FAILED",
                    )
                    reports.append({"environment": env_rec["name"], "release_id": rel["release_id"], "reconciled_to": "FAILED", "routed_digest": routed_digest})
                self.store.release_lease(env_rec["name"], force=True)
        return reports
