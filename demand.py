"""Start one trusted foreground model server, run a short batch and stop it."""
import argparse
import http.client
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

HOST = "127.0.0.1"
LIMIT = 1024 * 1024
MOCK = Path(__file__).resolve().with_name("mock_server.py")
# A Windows virtual environment can launch through a redirector process.
# Use the actual interpreter for the stdlib-only mock so its PID owns the socket.
MOCK_PYTHON = getattr(sys, "_base_executable", None) or sys.executable


def validate(prompts):
    if (not isinstance(prompts, list) or not 1 <= len(prompts) <= 32
            or any(not isinstance(p, str) or not p.strip() or len(p.encode()) > 16384
                   for p in prompts)):
        raise ValueError("Supply a JSON array of 1 to 32 nonempty prompts, each up to 16384 bytes")
    return prompts


def owns_listener(child, port):
    """Fail closed if the child is no longer listening on that exact loopback port."""
    if child.poll() is not None:
        return False
    if sys.platform == "win32":
        import ctypes
        import struct
        size = ctypes.c_ulong(0)
        query = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
        # TCP_TABLE_OWNER_PID_LISTENER, IPv4. Table rows have six DWORDs.
        for _ in range(4):
            buf = ctypes.create_string_buffer(size.value) if size.value else None
            rc = query(buf, ctypes.byref(size), False, socket.AF_INET, 3, 0)
            if rc == 122:
                continue
            if rc or not buf:
                raise OSError("Cannot verify the local listener")
            for i in range(struct.unpack_from("<I", buf)[0]):
                _, ip, local, _, _, pid = struct.unpack_from("<6I", buf, 4 + 24 * i)
                if pid == child.pid and ip == 0x0100007F and socket.ntohs(local & 65535) == port:
                    return True
            return False
        return False
    if sys.platform.startswith("linux"):
        proc = Path("/proc") / str(child.pid)
        ip = int.from_bytes(socket.inet_aton(HOST), sys.byteorder)
        address = f"{ip:08X}:{port:04X}"
        rows = (proc / "net/tcp").read_text().splitlines()[1:]
        inodes = {row[9] for row in map(str.split, rows)
                  if row[1] == address and row[3] == "0A"}
        if inodes:
            for fd in (proc / "fd").iterdir():
                try:
                    if os.readlink(fd) in {f"socket:[{n}]" for n in inodes}:
                        return True
                except FileNotFoundError:
                    continue
    return False


def request(child, port, timeout, payload=None):
    conn = http.client.HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.connect()
        if not owns_listener(child, port) or child.poll() is not None:
            raise RuntimeError("Listener does not belong to the launched process")
        if payload is None:
            conn.request("GET", "/health")
        else:
            conn.request("POST", "/v1/chat/completions", json.dumps(payload).encode(),
                         {"Content-Type": "application/json"})
        response = conn.getresponse()
        if payload is None and response.status == 503:
            return None
        if response.status != 200:
            raise RuntimeError(f"Unexpected HTTP status {response.status}")
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("Response too large")
        return json.loads(raw)
    finally:
        conn.close()


def stop(child):
    if child.poll() is None:
        child.terminate()
    try:
        child.wait(timeout=3)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=3)


def work(child, port, prompts, startup, timeout, tokens):
    deadline = time.monotonic() + startup
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(f"Server exited during startup with code {child.returncode}")
        try:
            health = request(child, port, min(1, startup))
            if isinstance(health, dict) and health.get("status") == "ok":
                break
        except (ConnectionError, TimeoutError, http.client.RemoteDisconnected):
            pass
        time.sleep(0.05)
    else:
        raise TimeoutError("Startup timed out")

    results = []
    for prompt in prompts:
        payload = {"model": "local", "messages": [{"role": "user", "content": prompt}],
                   "max_tokens": tokens, "stream": False}
        body = request(child, port, timeout, payload)
        try:
            choice = body["choices"][0]
            answer = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ValueError("Invalid chat completion") from None
        if (choice.get("finish_reason") != "stop" or not isinstance(answer, str)
                or not answer.strip() or choice["message"].get("tool_calls")):
            raise ValueError("Incomplete or unsupported completion")
        results.append(answer)
    return results


def launch(command, prompts, startup=90, timeout=120, tokens=256):
    validate(prompts)
    if sys.platform != "win32" and not sys.platform.startswith("linux"):
        raise RuntimeError("Listener validation requires Windows or Linux with /proc")
    if not all(math.isfinite(n) and 0 < n <= 3600 for n in (startup, timeout)):
        raise ValueError("Timeouts must be positive and at most 3600 seconds")
    if not 1 <= tokens <= 8192:
        raise ValueError("Choose 1 to 8192 output tokens")
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    args = [*command, "--host", HOST, "--port", str(port), "--alias", "local", "--offline"]
    child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        # Bound the full batch even if the server keeps trickling response bytes.
        deadline = threading.Timer(startup + len(prompts) * timeout + 1, child.kill)
        deadline.daemon = True
        deadline.start()
        try:
            answers = work(child, port, prompts, startup, timeout, tokens)
        finally:
            deadline.cancel()
            deadline.join()
    finally:
        stop(child)
    return {"answers": answers, "requests": len(answers), "stopped": True}


def command_for(server, model):
    if os.name == "nt" and any(str(p).replace("/", "\\").startswith("\\\\")
                               for p in (server, model)):
        raise ValueError("Use local files only")
    server, model = Path(server).resolve(strict=True), Path(model).resolve(strict=True)
    if (not server.is_file() or not os.access(server, os.X_OK)
            or (os.name == "nt" and server.suffix.lower() != ".exe")):
        raise ValueError("Supply a trusted executable file")
    if not model.is_file():
        raise ValueError("Supply an existing model file")
    return [str(server), "--model", str(model)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("demo", help="Run two synthetic requests with the bundled mock server")
    run = modes.add_parser("run", help="Read a JSON array of prompts from standard input")
    run.add_argument("--server", required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--startup", type=float, default=90)
    run.add_argument("--timeout", type=float, default=120)
    run.add_argument("--tokens", type=int, default=256)
    args = parser.parse_args()
    try:
        if args.mode == "demo":
            result = launch([MOCK_PYTHON, "-IB", str(MOCK)], ["first", "second"], 10, 5)
            result["demo"] = True
        else:
            raw = sys.stdin.buffer.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("Input exceeds 1 MiB")
            prompts = validate(json.loads(raw.decode("utf-8-sig")))
            result = launch(command_for(args.server, args.model), prompts,
                            args.startup, args.timeout, args.tokens)
        print(json.dumps(result))
    except (OSError, ValueError, RuntimeError, http.client.HTTPException,
            subprocess.SubprocessError) as error:
        parser.exit(1, json.dumps({"error": str(error)}) + "\n")


if __name__ == "__main__":
    main()
