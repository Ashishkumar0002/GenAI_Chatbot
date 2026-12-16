"""Runs user code in a throwaway Docker container. There is no unsafe fallback."""
import json
import shutil
import subprocess
import threading
import uuid

import config

LIMIT = 5_000_000  # most bytes accepted back from the container


def build_command(name: str) -> list[str]:
    memory = config.get("SANDBOX_MEMORY")
    # No volumes or -e flags: the code cannot see your files or secrets.
    return ["docker", "run", "--rm", "-i", "--name", name, "--pull", "never",
            "--network", "none", "--read-only", "--tmpfs", "/tmp:size=64m",
            "--memory", memory, "--memory-swap", memory, "--cpus", "1",
            "--pids-limit", "64", "--cap-drop", "ALL", "--log-driver", "none",
            "--security-opt", "no-new-privileges", "genai-sandbox"]


def _fail(message: str) -> dict:
    return {"ok": False, "output": message, "images": []}


def run_code(code: str, timeout: int = 15) -> dict:
    if not shutil.which("docker"):
        return _fail("Docker is not installed, so code cannot run safely.")
    name, timed_out = f"genai-{uuid.uuid4().hex}", threading.Event()
    process = subprocess.Popen(build_command(name), stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def stop() -> None:
        subprocess.run(["docker", "kill", name], capture_output=True, check=False)
        process.kill()

    timer = threading.Timer(timeout, lambda: (timed_out.set(), stop()))
    timer.start()
    try:
        process.stdin.write(code.encode())
        process.stdin.close()
        raw = process.stdout.read(LIMIT + 1)
        if len(raw) > LIMIT:
            stop()
            return _fail("Output is too large.")
        process.wait()
    except BrokenPipeError:
        raw = b""
    finally:
        timer.cancel()
    if timed_out.is_set():
        return _fail(f"Stopped: exceeded {timeout} seconds.")
    try:
        return json.loads(raw)
    except ValueError:
        return _fail("Run failed. Check that Docker is running, the genai-sandbox "
                     "image is built, and the code is within the memory limit.")
