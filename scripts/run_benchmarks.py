"""Run 10 successful and 5 controlled-failure releases with concurrent load and save sanitized benchmarks."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import statistics
import sys
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.smoke import run as run_smoke
from platform.adapters.local_slots import AllowlistedRunner, LocalTwoSlotAdapter
from platform.controller import ReleaseController
from platform.store import PlatformStore


def percentile(values, pct):
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(s[idx], 4)


def run_benchmark_suite(output_path: Path):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        store = PlatformStore("sqlite:///" + str(root / "bench.sqlite3"))
        store.migrate()
        runner = AllowlistedRunner(store, root / "runtime")
        adapter = LocalTwoSlotAdapter(store, runner)
        ctrl = ReleaseController(store, {"local_two_slot": adapter})

        store.ensure_environment(
            name="test-site",
            display_label="Test site",
            target_type="local_two_slot",
            disposable=True,
            requires_admin=False,
        )
        ext_url = runner.ensure_environment_runtime("test-site")

        artifacts = [
            ("v1", "sha256:" + "1" * 64, "cfg-1", "none"),
            ("v2", "sha256:" + "2" * 64, "cfg-2", "none"),
            ("bad-biz", "sha256:" + "3" * 64, "cfg-3", "business"),
            ("bad-ready", "sha256:" + "4" * 64, "cfg-4", "readiness"),
            ("bad-start", "sha256:" + "5" * 64, "cfg-5", "startup"),
            ("bad-slow", "sha256:" + "6" * 64, "cfg-6", "delay"),
        ]
        for aid, dig, cfg, fault in artifacts:
            store.save_artifact(
                {
                    "artifact_id": aid,
                    "display_name": aid,
                    "image_digest": dig,
                    "digest_source": "registry_manifest",
                    "configuration_version": cfg,
                    "schema_version": 2,
                    "compatible_schema_range": [1, 2],
                    "fault_mode": fault,
                    "created_by": "benchmark",
                }
            )

        # Seed initial good v1
        ctrl.submit_release(environment="test-site", artifact_id="v1", actor="bench", observation_seconds=0.01)
        durable = run_smoke(ext_url)["request_id"]

        stop_load = False
        bg_total = 0
        bg_errors = 0

        def load_worker():
            nonlocal bg_total, bg_errors
            while not stop_load:
                try:
                    with urlopen(ext_url + "/version", timeout=1.5) as resp:
                        if resp.status != 200:
                            bg_errors += 1
                except Exception:
                    bg_errors += 1
                bg_total += 1
                time.sleep(0.02)

        success_runs = []
        failure_runs = []

        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(load_worker)
            try:
                for i in range(10):
                    art_id = "v2" if i % 2 == 0 else "v1"
                    rel = ctrl.submit_release(
                        environment="test-site",
                        artifact_id=art_id,
                        actor="bench",
                        idempotency_key=f"bench-ok-{i}",
                        pre_existing_record_id=durable,
                        observation_seconds=0.02,
                    )[0]
                    success_runs.append(
                        {
                            "run": i + 1,
                            "release_id": rel["release_id"],
                            "artifact_id": art_id,
                            "status": rel["status"],
                            "deploy_seconds": rel["timings"].get("deploy_seconds"),
                        }
                    )

                scenarios = [
                    ("business_failure_green_liveness", "bad-biz", 2.0, None),
                    ("readiness_failure", "bad-ready", 2.0, None),
                    ("startup_failure", "bad-start", 2.0, None),
                    ("slow_response_timeout", "bad-slow", 0.05, None),
                    ("recovery_itself_fails", "bad-biz", 2.0, {"rollback_fault_override": "business"}),
                ]
                for idx, (label, art_id, sm_timeout, hooks) in enumerate(scenarios, start=1):
                    rel = ctrl.submit_release(
                        environment="test-site",
                        artifact_id=art_id,
                        actor="bench",
                        idempotency_key=f"bench-fail-{idx}",
                        pre_existing_record_id=durable,
                        smoke_timeout=sm_timeout,
                        observation_seconds=0.01,
                        test_hooks=hooks,
                    )[0]
                    failure_runs.append(
                        {
                            "scenario": label,
                            "release_id": rel["release_id"],
                            "status": rel["status"],
                            "failed_gate": rel["failed_gate"],
                            "recovery_verified": rel["recovery_verified"],
                            "detection_delay_seconds": rel["timings"].get("detection_delay_seconds"),
                            "recovery_verification_seconds": rel["timings"].get("recovery_verification_seconds"),
                            "total_seconds": rel["timings"].get("total_seconds"),
                        }
                    )
            finally:
                stop_load = True
                fut.result(timeout=5)
                runner.shutdown_all()

        deploy_times = [r["deploy_seconds"] for r in success_runs if r["deploy_seconds"] is not None]
        recovered = [r for r in failure_runs if r["status"] == "ROLLED_BACK" and r["recovery_verified"]]
        rec_times = [r["recovery_verification_seconds"] for r in recovered if r["recovery_verification_seconds"] is not None]

        report = {
            "cohort": "local_two_slot_disposable_benchmark",
            "target_profile": "local_two_slot",
            "successful_releases_count": len(success_runs),
            "successful_releases_passed": sum(1 for r in success_runs if r["status"] == "SUCCEEDED"),
            "failed_releases_count": len(failure_runs),
            "recovered_count": len(recovered),
            "recovery_failed_count": sum(1 for r in failure_runs if r["status"] == "RECOVERY_FAILED"),
            "deploy_time_seconds": {
                "p50": round(statistics.median(deploy_times), 4),
                "p95": percentile(deploy_times, 95),
                "max": round(max(deploy_times), 4),
            },
            "recovery_verification_seconds": {
                "p50": round(statistics.median(rec_times), 4) if rec_times else None,
                "p95": percentile(rec_times, 95),
                "max": round(max(rec_times), 4) if rec_times else None,
            },
            "background_load": {
                "total_requests": bg_total,
                "error_count": bg_errors,
                "error_rate": round(bg_errors / bg_total, 4) if bg_total else 0.0,
            },
            "success_runs": success_runs,
            "failure_runs": failure_runs,
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report


if __name__ == "__main__":
    out = ROOT / "evidence" / "benchmarks.json"
    res = run_benchmark_suite(out)
    print(json.dumps({k: res[k] for k in ("cohort", "successful_releases_passed", "failed_releases_count", "recovered_count", "recovery_failed_count", "deploy_time_seconds", "recovery_verification_seconds", "background_load")}, indent=2))
