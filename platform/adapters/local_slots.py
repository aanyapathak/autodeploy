"""Bounded local two-slot (blue/green) rollout adapter with reverse proxy and fenced runner."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from threading import Lock, Thread
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.service import create_server
from platform.adapters.base import AdapterError, DeploymentAdapter, FencingError, TargetAllowlistError

ALLOWED_SLOTS = ("blue", "green")
ALLOWED_FAULTS = frozenset({"none", "startup", "readiness", "business", "delay"})


class _ProxyState:
    def __init__(self, environment, app_db_url):
        self.environment = environment
        self.app_db_url = app_db_url
        self.lock = Lock()
        self.active_slot = None
        self.active_url = None
        self.mutation_generation = 0
        self.slots = {}  # slot_name -> {"server": ..., "thread": ..., "url": ..., "artifact": ...}


def _start_proxy_server(proxy_state: _ProxyState, host="127.0.0.1", port=0):
    class ProxyHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _handle(self):
            with proxy_state.lock:
                upstream = proxy_state.active_url
                active_slot = proxy_state.active_slot
                gen = proxy_state.mutation_generation
            if not upstream:
                raw = json.dumps({"error": "no_active_slot", "environment": proxy_state.environment}).encode()
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length > 0 else None
            headers = {}
            for h in ("Content-Type", "Idempotency-Key", "X-Synthetic-Check"):
                val = self.headers.get(h)
                if val is not None:
                    headers[h] = val
            req = Request(upstream + self.path, data=body, headers=headers, method=self.command)
            try:
                with urlopen(req, timeout=5) as resp:
                    resp_body = resp.read()
                    status = resp.status
                    ctype = resp.headers.get("Content-Type", "application/json")
                    req_id = resp.headers.get("X-Request-ID")
            except HTTPError as exc:
                resp_body = exc.read()
                status = exc.code
                ctype = exc.headers.get("Content-Type", "application/json")
                req_id = exc.headers.get("X-Request-ID")
            except (URLError, OSError):
                resp_body = json.dumps({"error": "upstream_unavailable"}).encode()
                status = 502
                ctype = "application/json"
                req_id = None

            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(resp_body)))
            self.send_header("X-LaunchControl-Slot", active_slot or "none")
            self.send_header("X-LaunchControl-Generation", str(gen))
            if req_id:
                self.send_header("X-Request-ID", req_id)
            self.end_headers()
            self.wfile.write(resp_body)

        do_GET = _handle
        do_POST = _handle

    server = ThreadingHTTPServer((host, port), ProxyHandler)
    server.daemon_threads = True
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://{host}:{server.server_port}"


class AllowlistedRunner:
    """Privileged-boundary local runner accepting only allowlisted template and slot operations."""

    def __init__(self, store, base_data_dir):
        self.store = store
        self.base_data_dir = Path(base_data_dir)
        self.base_data_dir.mkdir(parents=True, exist_ok=True)
        self._env_states = {}
        self._proxy_servers = {}
        self._runner_lock = Lock()

    def ensure_environment_runtime(self, environment, app_db_url=None):
        with self._runner_lock:
            if environment in self._env_states:
                return self._env_states[environment]["proxy_url"]
            db_url = app_db_url or f"sqlite:///{(self.base_data_dir / f'{environment}_app.sqlite3').as_posix()}"
            state = _ProxyState(environment, db_url)
            server, thread, proxy_url = _start_proxy_server(state)
            self._env_states[environment] = {
                "state": state,
                "proxy_url": proxy_url,
                "proxy_server": server,
                "proxy_thread": thread,
            }
            self.store.update_environment(environment, external_url=proxy_url)
            return proxy_url

    def _stop_slot_unlocked(self, state: _ProxyState, slot_name):
        slot_info = state.slots.pop(slot_name, None)
        if slot_info:
            try:
                slot_info["server"].shutdown()
                slot_info["server"].server_close()
                slot_info["thread"].join(2)
            except Exception:
                pass

    def start_slot(self, environment, slot_name, artifact, lease_token, lease_generation, fault_override=None):
        """Start an allowlisted reference-app slot using the shared persistent application DB."""
        if slot_name not in ALLOWED_SLOTS:
            raise TargetAllowlistError(f"Slot {slot_name!r} is not allowlisted")
        env_rec = self.store.get_environment(environment)
        if not env_rec:
            raise TargetAllowlistError(f"Unknown environment {environment!r}")
        if not self.store.verify_lease(environment, lease_token, lease_generation):
            raise FencingError("Stale or invalid environment lease when starting candidate slot")

        fault = fault_override if fault_override is not None else artifact.get("fault_mode", "none")
        if fault not in ALLOWED_FAULTS:
            raise TargetAllowlistError(f"Fault mode {fault!r} is not allowlisted")
        if fault != "none" and not env_rec["disposable"]:
            raise TargetAllowlistError(f"Fault injection rejected on non-disposable environment {environment!r}")

        self.ensure_environment_runtime(environment)
        rt = self._env_states[environment]
        state: _ProxyState = rt["state"]

        with state.lock:
            self._stop_slot_unlocked(state, slot_name)
            env_patch = {
                "COMMIT_SHA": artifact.get("commit_sha") or "none",
                "IMAGE_VERSION": artifact.get("image_tag_display") or artifact["artifact_id"],
                "IMAGE_DIGEST": artifact["image_digest"],
                "CONFIGURATION_VERSION": artifact["configuration_version"],
                "APP_ENV": environment,
                "ALLOW_TEST_FAULTS": "1" if fault != "none" else "0",
                "ALLOW_DISPOSABLE_FAULTS": "1" if (fault != "none" and env_rec["disposable"]) else "0",
            }
            old_env = {k: os.environ.get(k) for k in env_patch}
            try:
                os.environ.update(env_patch)
                delay = 0.25 if fault == "delay" else 0.0
                srv = create_server(
                    host="127.0.0.1",
                    port=0,
                    database_url=state.app_db_url,
                    fault=fault,
                    delay=delay,
                )
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

            thread = Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            slot_url = f"http://127.0.0.1:{srv.server_port}"
            state.slots[slot_name] = {
                "server": srv,
                "thread": thread,
                "url": slot_url,
                "artifact": artifact,
            }
            return {
                "slot": slot_name,
                "candidate_url": slot_url,
                "external_url": rt["proxy_url"],
                "app_db_url": state.app_db_url,
            }

    def switch_slot(self, environment, slot_name, lease_token, lease_generation):
        """Atomically switch proxy pointer after verifying lease generation ownership."""
        if slot_name not in ALLOWED_SLOTS:
            raise TargetAllowlistError(f"Slot {slot_name!r} is not allowlisted")
        rt = self._env_states.get(environment)
        if not rt:
            raise AdapterError(f"Runtime not initialized for {environment!r}")
        state: _ProxyState = rt["state"]
        with state.lock:
            if not self.store.verify_lease(environment, lease_token, lease_generation):
                raise FencingError(
                    f"Fenced route switch rejected: lease generation {lease_generation} is stale or released"
                )
            if lease_generation <= state.mutation_generation:
                raise FencingError(
                    f"Fenced route switch rejected: generation {lease_generation} <= current {state.mutation_generation}"
                )
            slot_info = state.slots.get(slot_name)
            if not slot_info:
                raise AdapterError(f"Target slot {slot_name!r} is not running")
            state.active_slot = slot_name
            state.active_url = slot_info["url"]
            state.mutation_generation = int(lease_generation)
            return {
                "routed_slot": slot_name,
                "external_url": rt["proxy_url"],
                "mutation_generation": state.mutation_generation,
            }

    def get_app_db_url(self, environment):
        self.ensure_environment_runtime(environment)
        return self._env_states[environment]["state"].app_db_url

    def read_routed_state(self, environment):
        rt = self._env_states.get(environment)
        if not rt:
            return {"routed": False, "routed_slot": None, "routed_digest": None, "external_url": None}
        state: _ProxyState = rt["state"]
        with state.lock:
            active_slot = state.active_slot
            gen = state.mutation_generation
        proxy_url = rt["proxy_url"]
        if not active_slot:
            return {
                "routed": False,
                "routed_slot": None,
                "routed_digest": None,
                "external_url": proxy_url,
                "mutation_generation": gen,
            }
        try:
            with urlopen(proxy_url + "/version", timeout=2) as resp:
                ver = json.load(resp)
            return {
                "routed": True,
                "routed_slot": active_slot,
                "routed_digest": ver.get("image_digest"),
                "routed_config_version": ver.get("configuration_version"),
                "routed_schema_version": ver.get("schema_version"),
                "external_url": proxy_url,
                "mutation_generation": gen,
            }
        except Exception as exc:
            return {
                "routed": False,
                "routed_slot": active_slot,
                "routed_digest": None,
                "external_url": proxy_url,
                "mutation_generation": gen,
                "probe_error": str(exc),
            }

    def shutdown_all(self):
        with self._runner_lock:
            for rt in self._env_states.values():
                state: _ProxyState = rt["state"]
                with state.lock:
                    for slot_name in list(state.slots):
                        self._stop_slot_unlocked(state, slot_name)
                try:
                    rt["proxy_server"].shutdown()
                    rt["proxy_server"].server_close()
                except Exception:
                    pass
            self._env_states.clear()


class LocalTwoSlotAdapter(DeploymentAdapter):
    """DeploymentAdapter backed by AllowlistedRunner managing blue/green HTTP slots."""

    def __init__(self, store, runner: AllowlistedRunner):
        self.store = store
        self.runner = runner

    def _choose_candidate_slot(self, environment):
        routed = self.runner.read_routed_state(environment)
        current_slot = routed.get("routed_slot")
        return "green" if current_slot == "blue" else "blue"

    def deploy_candidate(self, environment, artifact, lease_token, lease_generation, fault_override=None):
        slot = self._choose_candidate_slot(environment)
        return self.runner.start_slot(
            environment=environment,
            slot_name=slot,
            artifact=artifact,
            lease_token=lease_token,
            lease_generation=lease_generation,
            fault_override=fault_override,
        )

    def switch_route(self, environment, candidate_handle, lease_token, lease_generation):
        return self.runner.switch_slot(
            environment=environment,
            slot_name=candidate_handle["slot"],
            lease_token=lease_token,
            lease_generation=lease_generation,
        )

    def rollback_to_previous(self, environment, previous_artifact, lease_token, lease_generation, fault_override=None):
        slot = self._choose_candidate_slot(environment)
        handle = self.runner.start_slot(
            environment=environment,
            slot_name=slot,
            artifact=previous_artifact,
            lease_token=lease_token,
            lease_generation=lease_generation,
            fault_override=fault_override,
        )
        switched = self.switch_route(environment, handle, lease_token, lease_generation)
        return {**handle, **switched}

    def read_routed_state(self, environment):
        return self.runner.read_routed_state(environment)
