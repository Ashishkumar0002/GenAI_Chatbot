"""Runs user code in a throwaway Docker container. There is no unsafe fallback."""
import base64
import io
import json
import shutil
import subprocess
import threading
import uuid

from PIL import Image
import config

LIMIT = 5_000_000
MAX_IMAGE = 1_000_000
SLOTS = threading.BoundedSemaphore(2)  # process-wide; no unbounded queue

def validate_result(raw):
    try:
        if len(raw) > LIMIT:
            raise ValueError("Response too large")
        result = json.loads(raw)
        if (type(result) is not dict or set(result) != {"ok", "output", "images"}
                or type(result["ok"]) is not bool or type(result["output"]) is not str
                or len(result["output"]) > 20000 or type(result["images"]) is not list
                or len(result["images"]) > 4):
            raise ValueError("Invalid sandbox schema")
        total = 0
        for encoded in result["images"]:
            if type(encoded) is not str or len(encoded) > 4 * ((MAX_IMAGE + 2) // 3):
                raise ValueError("Invalid image")
            data = base64.b64decode(encoded, validate=True)
            total += len(data)
            if len(data) > MAX_IMAGE or total > 3 * MAX_IMAGE:
                raise ValueError("Image too large")
            with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
                if image.width * image.height > 4_000_000 or max(image.size) > 4096:
                    raise ValueError("Image dimensions exceed limit")
                image.verify()
        return result
    except Exception:
        return _fail("Invalid or oversized sandbox response.")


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
    if not SLOTS.acquire(blocking=False):
        return _fail("The interpreter is busy. Try again after a running job finishes.")
    try:
        return _run_code(code, timeout)
    finally:
        SLOTS.release()


def _run_code(code: str, timeout: int = 15) -> dict:
    if not shutil.which("docker"):
        return _fail("Docker is not installed, so code cannot run safely.")
    name, timed_out = f"genai-{uuid.uuid4().hex}", threading.Event()
    try:
        process = subprocess.Popen(build_command(name), stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return _fail("Could not start the sandbox.")

    def stop() -> None:
        try:
            subprocess.run(["docker", "kill", name], capture_output=True, check=False, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            if process.poll() is None:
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
        if process.poll() is None:
            stop()
        process.wait()
        if timer.is_alive():
            timer.join()
    if timed_out.is_set():
        return _fail(f"Stopped: exceeded {timeout} seconds.")
    return validate_result(raw)
