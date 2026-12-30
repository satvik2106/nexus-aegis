"""The only component with access to the Docker socket. It accepts source files and nothing else:
the image, command, limits and isolation settings are fixed here and cannot be influenced by a request.
"""

import base64
import json
import os
import re
import secrets
import struct
import time

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, field_validator

IMAGE = os.environ.get("SANDBOX_IMAGE", "nexus-aegis-sandbox-exec")
TOKEN = os.environ["SANDBOX_TOKEN"]
SOCKET = os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")
TIMEOUT_S = 60
MAX_BYTES = 128 * 1024
NAME = re.compile(r"^[a-z_][a-z0-9_]{0,40}\.py$")
LIMITS = {"memory_mb": 256, "cpus": 0.5, "pids": 64, "tmpfs_mb": 32, "timeout_s": TIMEOUT_S}


class RunIn(BaseModel):
    files: dict[str, str]

    @field_validator("files")
    def bounded(cls, files: dict[str, str]) -> dict[str, str]:
        if not 1 <= len(files) <= 8 or not all(NAME.fullmatch(n) for n in files):
            raise ValueError("expected 1-8 plain Python file names")
        if sum(len(c.encode()) for c in files.values()) > MAX_BYTES:
            raise ValueError("files are too large")
        return files


def container_spec(files: dict[str, str]) -> dict:
    payload = base64.b64encode(json.dumps(files).encode()).decode()
    return {
        "Image": IMAGE,
        "Env": [f"SANDBOX_FILES={payload}"],
        "User": "10001:10001",
        "NetworkDisabled": True,
        "Labels": {"nexus.sandbox": "1"},
        "HostConfig": {
            "NetworkMode": "none",
            "ReadonlyRootfs": True,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges"],
            "Memory": LIMITS["memory_mb"] * 1024 * 1024,
            "MemorySwap": LIMITS["memory_mb"] * 1024 * 1024,
            "NanoCpus": int(LIMITS["cpus"] * 1_000_000_000),
            "PidsLimit": LIMITS["pids"],
            "Tmpfs": {"/tmp": f"rw,noexec,nosuid,size={LIMITS['tmpfs_mb']}m,mode=1777"},
            "LogConfig": {"Type": "json-file", "Config": {"max-size": "1m", "max-file": "1"}},
        },
    }


def demux(raw: bytes) -> str:
    """Docker multiplexes stdout and stderr with an 8-byte header per frame."""
    out, offset = [], 0
    while offset + 8 <= len(raw):
        length = struct.unpack(">I", raw[offset + 4:offset + 8])[0]
        out.append(raw[offset + 8:offset + 8 + length])
        offset += 8 + length
    return b"".join(out).decode(errors="replace")


def parse_result(logs: str) -> dict | None:
    for line in reversed(logs.splitlines()):
        if line.startswith("SANDBOX_RESULT "):
            try:
                return json.loads(line.removeprefix("SANDBOX_RESULT "))
            except ValueError:
                return None
    return None


def docker() -> httpx.Client:
    return httpx.Client(transport=httpx.HTTPTransport(uds=SOCKET), base_url="http://docker", timeout=TIMEOUT_S + 10)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def authorised(x_sandbox_token: str = Header(default="")) -> None:
    if not secrets.compare_digest(x_sandbox_token, TOKEN):
        raise HTTPException(401, "invalid sandbox token")


@app.get("/health")
def health():
    try:
        with docker() as client:
            client.get(f"/images/{IMAGE}/json").raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(503, "sandbox image or Docker engine unavailable") from exc
    return {"status": "ok"}


@app.post("/run", dependencies=[Depends(authorised)])
def run(body: RunIn):
    started = time.monotonic()
    with docker() as client:
        try:
            created = client.post("/containers/create", json=container_spec(body.files))
            created.raise_for_status()
            cid = created.json()["Id"]
        except httpx.HTTPError as exc:
            raise HTTPException(503, "could not create the sandbox container") from exc
        try:
            client.post(f"/containers/{cid}/start").raise_for_status()
            try:
                exit_code = client.post(f"/containers/{cid}/wait", timeout=TIMEOUT_S).json()["StatusCode"]
            except httpx.TimeoutException:
                client.post(f"/containers/{cid}/kill")
                raise HTTPException(504, "sandbox run exceeded its time limit") from None
            logs = client.get(f"/containers/{cid}/logs", params={"stdout": True, "stderr": True, "tail": "200"})
            result = parse_result(demux(logs.content))
        except httpx.HTTPError as exc:
            raise HTTPException(503, "sandbox run failed") from exc
        finally:
            client.delete(f"/containers/{cid}", params={"force": True, "v": True})
    if result is None:
        raise HTTPException(502, f"sandbox produced no result (exit code {exit_code})")
    return {**result, "exit_code": exit_code, "duration_s": round(time.monotonic() - started, 2),
            "isolation": {"network": "none", "root_filesystem": "read-only", "capabilities": "none",
                          "user": "10001", **LIMITS}}
