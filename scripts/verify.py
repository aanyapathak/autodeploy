"""Single cross-platform build and test verification entrypoint for local and CI use."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def run_step(cmd, cwd=ROOT, env=None):
    merged_env = {**os.environ, **(env or {})}
    print(f">>> {' '.join(cmd)} (cwd={cwd})")
    proc = subprocess.run(cmd, cwd=cwd, env=merged_env)
    if proc.returncode != 0:
        sys.exit(proc.returncode)


def main():
    run_step([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], env={"RUN_POSTGRES_INTEGRATION": "0"})
    run_step(
        [
            sys.executable,
            "-m",
            "py_compile",
            "app/service.py",
            "app/asgi.py",
            "app/smoke.py",
            "platform/api.py",
            "platform/controller.py",
            "platform/store.py",
            "platform/artifacts.py",
            "platform/auth.py",
            "platform/adapters/local_slots.py",
            "platform/adapters/ecs.py",
        ]
    )
    npm_bin = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm_bin:
        raise RuntimeError("npm is required to typecheck and build web/")
    web_dir = ROOT / "web"
    run_step([npm_bin, "run", "typecheck"], cwd=web_dir)
    run_step([npm_bin, "run", "build"], cwd=web_dir)
    print("ALL VERIFICATION STEPS PASSED")


if __name__ == "__main__":
    main()
