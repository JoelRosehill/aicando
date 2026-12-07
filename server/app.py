"""Small single-process relay and answer service for AICanDo."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field


ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def load_env() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


load_env()
ENROLLMENT_KEY = os.getenv("AICANDO_ENROLLMENT_KEY", "")
DEEPSEEK_KEY = os.getenv("DEEPSEEK_API_KEY", "")
MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
COOKIE_SECURE = os.getenv("AICANDO_COOKIE_SECURE", "false").lower() == "true"
if not ENROLLMENT_KEY:
    raise RuntimeError("AICANDO_ENROLLMENT_KEY is required in .env")

app = FastAPI(title="AICanDo")


@dataclass
class Device:
    id: str
    name: str
    token: str
    code: str
    code_deadline: float
    websocket: WebSocket | None = None
    job: dict[str, Any] = field(default_factory=lambda: {"status": "idle", "answers": []})
    screenshot: bytes | None = None
    task: asyncio.Task | None = None
    capture_deadline: float = 0


devices: dict[str, Device] = {}
sessions: dict[str, str] = {}
pair_attempts: dict[str, list[float]] = {}


class RegisterBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    device_id: str | None = None
    device_token: str | None = None


class PairBody(BaseModel):
    code: str = Field(pattern=r"^\d{8}$")


class CaptureBody(BaseModel):
    mode: str = Field(pattern=r"^(auto|assist)$")


class TypeBody(BaseModel):
    answer_id: str


def current_device(request: Request) -> Device:
    session = request.cookies.get("aicando_session", "")
    device_id = sessions.get(session)
    if not device_id or device_id not in devices:
        raise HTTPException(401, "Pair this phone with the computer")
    return devices[device_id]


def public_state(device: Device) -> dict[str, Any]:
    job = device.job
    return {
        "device": device.name,
        "connected": device.websocket is not None,
        "status": job.get("status", "idle"),
        "message": job.get("message", ""),
        "answers": job.get("answers", []),
        "mode": job.get("mode", "assist"),
        "job_id": job.get("id"),
        "has_screenshot": device.screenshot is not None,
    }


async def send(device: Device, payload: dict[str, Any]) -> None:
    if device.websocket is None:
        raise HTTPException(409, "Computer is disconnected")
    try:
        await device.websocket.send_json(payload)
    except Exception as exc:
        device.websocket = None
        raise HTTPException(409, "Computer disconnected") from exc


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/app.js")
def javascript() -> FileResponse:
    return FileResponse(WEB / "app.js", media_type="text/javascript")


@app.get("/style.css")
def stylesheet() -> FileResponse:
    return FileResponse(WEB / "style.css", media_type="text/css")


@app.get("/health")
def health() -> dict[str, bool]:
    return {"ok": True}


@app.post("/api/register")
def register(body: RegisterBody, request: Request) -> dict[str, str]:
    supplied = request.headers.get("x-enrollment-key", "")
    if not secrets.compare_digest(supplied, ENROLLMENT_KEY):
        raise HTTPException(403, "Enrollment key is incorrect")
    code = f"{secrets.randbelow(100_000_000):08d}"
    old = devices.get(body.device_id or "")
    if old and body.device_token and secrets.compare_digest(old.token, body.device_token):
        old.name = body.name
        old.code = code
        old.code_deadline = time.time() + 600
        return {"device_id": old.id, "device_token": old.token, "pairing_code": code}
    device_id = secrets.token_urlsafe(16)
    token = secrets.token_urlsafe(32)
    devices[device_id] = Device(device_id, body.name, token, code, time.time() + 600)
    return {"device_id": device_id, "device_token": token, "pairing_code": code}


@app.post("/api/pair")
def pair(body: PairBody, request: Request, response: Response) -> dict[str, str]:
    ip = request.client.host if request.client else "unknown"
    now = time.time()
    recent = [t for t in pair_attempts.get(ip, []) if now - t < 600]
    if len(recent) >= 10:
        raise HTTPException(429, "Too many pairing attempts; try again later")
    recent.append(now)
    pair_attempts[ip] = recent
    device = next((d for d in devices.values() if d.code == body.code and d.code_deadline > now), None)
    if device is None:
        raise HTTPException(404, "Code not found or expired")
    device.code_deadline = 0
    session = secrets.token_urlsafe(32)
    sessions[session] = device.id
    response.set_cookie("aicando_session", session, httponly=True, samesite="strict", secure=COOKIE_SECURE, max_age=60 * 60 * 24 * 30)
    return {"device": device.name}


@app.post("/api/logout")
def logout(request: Request, response: Response) -> dict[str, bool]:
    sessions.pop(request.cookies.get("aicando_session", ""), None)
    response.delete_cookie("aicando_session")
    return {"ok": True}


@app.get("/api/state")
def state(request: Request) -> dict[str, Any]:
    return public_state(current_device(request))


@app.get("/api/screenshot")
def screenshot(request: Request) -> Response:
    device = current_device(request)
    if not device.screenshot:
        raise HTTPException(404, "No screenshot yet")
    return Response(device.screenshot, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/capture")
async def capture(body: CaptureBody, request: Request) -> dict[str, str]:
    device = current_device(request)
    if device.job.get("status") in {"capturing", "reading", "filling"}:
        raise HTTPException(409, "Capture already in progress")
    job_id = secrets.token_urlsafe(12)
    device.job = {"id": job_id, "mode": body.mode, "status": "capturing", "message": "Capturing screen", "answers": []}
    device.screenshot = None
    device.capture_deadline = time.time() + 120
    await send(device, {"type": "capture", "job_id": job_id})
    return {"job_id": job_id}


@app.post("/api/stop")
async def stop(request: Request) -> dict[str, bool]:
    device = current_device(request)
    if device.task:
        device.task.cancel()
    device.job["status"] = "stopped"
    device.job["message"] = "Stopped"
    if device.websocket:
        await send(device, {"type": "stop"})
    return {"ok": True}


@app.post("/api/type")
async def type_answer(body: TypeBody, request: Request) -> dict[str, bool]:
    device = current_device(request)
    answer = next((a for a in device.job.get("answers", []) if a["id"] == body.answer_id), None)
    if answer is None or answer["kind"] != "text":
        raise HTTPException(404, "Text answer not found")
    await send(device, {"type": "type", "text": answer["text"], "job_id": device.job.get("id")})
    return {"ok": True}


def parse_answers(raw: str) -> list[dict[str, Any]]:
    content = raw.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content)
    parsed = json.loads(content)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("answers"), list):
        raise ValueError("Model did not return an answers list")
    cleaned = []
    for item in parsed["answers"][:20]:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if kind not in {"text", "single", "multi"}:
            continue
        question = str(item.get("question", ""))[:500]
        text = str(item.get("text", ""))[:2000]
        choices = item.get("choices", [])
        if not isinstance(choices, list):
            choices = []
        choices = [str(x)[:300] for x in choices[:12]]
        selected = item.get("currently_selected")
        if not isinstance(selected, list) or len(selected) != len(choices) or not all(type(x) is bool for x in selected):
            selected = None
        target = item.get("target")
        if not isinstance(target, dict) or not all(isinstance(target.get(k), (float, int)) and 0 <= target[k] <= 1 for k in ("x", "y")):
            target = None
        option_targets = []
        for point in item.get("option_targets", []) if isinstance(item.get("option_targets"), list) else []:
            if isinstance(point, dict) and all(isinstance(point.get(k), (float, int)) and 0 <= point[k] <= 1 for k in ("x", "y")):
                option_targets.append({"x": float(point["x"]), "y": float(point["y"])})
        cleaned.append({
            "id": secrets.token_urlsafe(6), "kind": kind, "question": question,
            "text": text, "choices": choices, "target": target,
            "option_targets": option_targets, "currently_selected": selected,
            "note": str(item.get("note", ""))[:300],
        })
    return cleaned


PROMPT = """You are reading a screenshot of a user's ordinary work or practice task. Return ONLY a JSON object with an answers array. Each item: {kind: 'text'|'single'|'multi', question: short question, text: exact text answer for text fields or '', choices: selected visible option labels for single/multi or [], target: {x,y} for the center of a text input or null, option_targets: [{x,y}] aligned with choices for visible option centers, currently_selected: [true|false] aligned with choices only if you can clearly see each current checkbox/radio state, otherwise null, note: short uncertainty note}. Coordinates are fractions 0..1 of the WHOLE screenshot, not pixels. Include only questions that are actually visible. If an answer requires missing organization-specific facts, state that in note and leave text/choices empty. Never invent a click coordinate or selected state. Never include submit buttons. Example: {\"answers\":[{\"kind\":\"text\",\"question\":\"1+1\",\"text\":\"2\",\"choices\":[],\"target\":{\"x\":0.5,\"y\":0.7},\"option_targets\":[],\"currently_selected\":null,\"note\":\"\"}]}"""


async def analyze(device: Device, job_id: str, jpeg: bytes) -> None:
    try:
        if not DEEPSEEK_KEY:
            raise RuntimeError("Server DeepSeek API key is not configured")
        encoded = base64.b64encode(jpeg).decode("ascii")
        payload = {"model": MODEL, "messages": [{"role": "user", "content": [
            {"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + encoded, "detail": "original"}},
        ]}], "temperature": 0}
        async with httpx.AsyncClient(timeout=90) as client:
            response = await client.post("https://api.deepseek.com/chat/completions", json=payload, headers={"Authorization": "Bearer " + DEEPSEEK_KEY})
            response.raise_for_status()
            raw = response.json()["choices"][0]["message"]["content"]
        answers = parse_answers(raw)
        if device.job.get("id") != job_id or device.job.get("status") == "stopped":
            return
        device.job["answers"] = answers
        if device.job.get("mode") == "auto":
            actionable = [a for a in answers if (a["kind"] == "text" and a["text"] and a["target"]) or (a["kind"] == "single" and len(a["choices"]) == 1 and len(a["option_targets"]) == 1) or (a["kind"] == "multi" and a["choices"] and len(a["option_targets"]) == len(a["choices"]) and a["currently_selected"] is not None)]
            if actionable:
                device.job["status"] = "filling"
                device.job["message"] = "Entering answers"
                await send(device, {"type": "fill", "job_id": job_id, "answers": actionable})
                return
        device.job["status"] = "done"
        device.job["message"] = "Answers ready" if answers else "No clear questions found"
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        if device.job.get("id") == job_id and device.job.get("status") != "stopped":
            device.job["status"] = "error"
            device.job["message"] = f"Answer service failed: {type(exc).__name__}: {str(exc)[:160]}"


@app.websocket("/ws/agent/{device_id}")
async def agent(websocket: WebSocket, device_id: str) -> None:
    device = devices.get(device_id)
    supplied = websocket.headers.get("authorization", "").removeprefix("Bearer ")
    if device is None or not secrets.compare_digest(supplied, device.token):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    if device.websocket and device.websocket is not websocket:
        await device.websocket.close(code=1000)
    device.websocket = websocket
    try:
        while True:
            message = await websocket.receive_json()
            if not isinstance(message, dict):
                continue
            kind = message.get("type")
            job_id = message.get("job_id")
            if kind == "screenshot" and job_id == device.job.get("id") and device.job.get("status") == "capturing" and time.time() <= device.capture_deadline:
                data = message.get("jpeg", "")
                if not isinstance(data, str) or len(data) > 16_000_000:
                    raise ValueError("Screenshot too large")
                jpeg = base64.b64decode(data, validate=True)
                if not jpeg.startswith(b"\xff\xd8"):
                    raise ValueError("Expected JPEG")
                device.screenshot = jpeg
                device.job["status"] = "reading"
                device.job["message"] = "Reading screen"
                device.task = asyncio.create_task(analyze(device, job_id, jpeg))
            elif kind == "fill_result" and job_id == device.job.get("id") and device.job.get("status") == "filling":
                device.job["status"] = "done"
                device.job["message"] = str(message.get("message", "Finished"))[:200]
                device.job["results"] = message.get("results", [])
            elif kind == "local_stop" and job_id == device.job.get("id"):
                if device.task:
                    device.task.cancel()
                device.job["status"] = "stopped"
                device.job["message"] = "Stopped on computer"
            elif kind == "error" and job_id == device.job.get("id"):
                device.job["status"] = "error"
                device.job["message"] = str(message.get("message", "Computer error"))[:200]
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        if device.websocket is websocket:
            device.websocket = None
            if device.job.get("status") in {"capturing", "filling"}:
                device.job["status"] = "error"
                device.job["message"] = "Computer disconnected"
