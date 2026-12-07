"""Portable Windows desktop companion. No installation or elevated privileges."""
from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import socket
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from urllib.parse import urlsplit, urlunsplit

import httpx
from PIL import ImageGrab
from websockets.sync.client import connect


if sys.platform != "win32":
    raise SystemExit("The portable desktop client currently supports Windows only")

try:
    ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

USER32 = ctypes.windll.user32
ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"


def settings() -> dict:
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"server_url": "http://127.0.0.1:8765", "enrollment_key": ""}


def save_settings(server_url: str, enrollment_key: str, identity: dict | None = None) -> None:
    data = {"server_url": server_url, "enrollment_key": enrollment_key}
    if identity:
        data.update({"device_id": identity["device_id"], "device_token": identity["device_token"]})
    CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_ulonglong)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_ulonglong)]


class INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("union", INPUT_UNION)]


USER32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int]
USER32.SendInput.restype = ctypes.c_uint


def virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Physical desktop rectangle, including monitors left/above the primary."""
    return tuple(USER32.GetSystemMetrics(index) for index in (76, 77, 78, 79))


def point_from_relative(target: dict, bounds: tuple[int, int, int, int]) -> tuple[int, int]:
    left, top, width, height = bounds
    if width <= 0 or height <= 0:
        raise RuntimeError("Invalid desktop dimensions")
    x = max(0.0, min(1.0, float(target["x"])))
    y = max(0.0, min(1.0, float(target["y"])))
    return (left + min(width - 1, int(x * width)), top + min(height - 1, int(y * height)))


def is_blank_capture(image) -> bool:
    sample = image.convert("L")
    sample.thumbnail((160, 90))
    return sample.getextrema()[1] <= 12


def key(vk: int, flags: int = 0, scan: int = 0) -> None:
    event = INPUT(1, INPUT_UNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))
    if USER32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT)) != 1:
        raise RuntimeError("Windows blocked keyboard input")


def type_text(value: str, stopped: threading.Event) -> None:
    for char in value[:2000]:
        if stopped.is_set():
            raise RuntimeError("Stopped")
        if char == "\n":
            key(0x0D)
            key(0x0D, 2)
        else:
            for offset in range(0, len(char.encode("utf-16-le", "surrogatepass")), 2):
                scan = int.from_bytes(char.encode("utf-16-le", "surrogatepass")[offset:offset + 2], "little")
                key(0, 4, scan)
                key(0, 6, scan)


def replace_field(value: str, stopped: threading.Event) -> None:
    key(0x11)
    key(0x41)
    key(0x41, 2)
    key(0x11, 2)
    type_text(value, stopped)


def click(x: int, y: int) -> None:
    if not USER32.SetCursorPos(x, y):
        raise RuntimeError("Could not move mouse")
    down = INPUT(0, INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, 0x0002, 0, 0)))
    up = INPUT(0, INPUT_UNION(mi=MOUSEINPUT(0, 0, 0, 0x0004, 0, 0)))
    pair = (INPUT * 2)(down, up)
    if USER32.SendInput(2, pair, ctypes.sizeof(INPUT)) != 2:
        raise RuntimeError("Windows blocked mouse input")


def ws_url(server_url: str, device_id: str) -> str:
    p = urlsplit(server_url)
    return urlunsplit(("wss" if p.scheme == "https" else "ws", p.netloc, "/ws/agent/" + device_id, "", ""))


class Agent:
    def __init__(self, app: "Window") -> None:
        self.app = app
        self.stop_event = threading.Event()
        self.ws = None
        self.ws_lock = threading.Lock()
        self.snapshot: dict | None = None
        self.current_job: str | None = None
        self.connected = False
        self.last_type_job: str | None = None

    def send(self, value: dict) -> None:
        with self.ws_lock:
            if self.ws:
                self.ws.send(json.dumps(value))

    def local_stop(self) -> None:
        self.stop_event.set()
        self.app.update_status("Stopped locally")
        if self.current_job:
            try:
                self.send({"type": "local_stop", "job_id": self.current_job})
            except Exception:
                pass

    def run(self, url: str, enrollment_key: str) -> None:
        if not url.startswith(("http://", "https://")):
            self.app.update_status("Server URL must begin with http:// or https://")
            self.app.connecting = False
            return
        if not enrollment_key:
            self.app.update_status("Enter the server enrollment key")
            self.app.connecting = False
            return
        while True:
            try:
                saved = settings()
                identity_hint = {k: saved[k] for k in ("device_id", "device_token") if k in saved} if saved.get("server_url") == url else {}
                with httpx.Client(timeout=15) as http:
                    response = http.post(url.rstrip("/") + "/api/register", json={"name": socket.gethostname(), **identity_hint}, headers={"x-enrollment-key": enrollment_key})
                    response.raise_for_status()
                    identity = response.json()
                save_settings(url, enrollment_key, identity)
                self.app.update_code(identity["pairing_code"])
                self.app.update_status("Connecting to server")
                with connect(ws_url(url, identity["device_id"]), additional_headers={"Authorization": "Bearer " + identity["device_token"]}, open_timeout=15, ping_interval=20, max_size=22_000_000) as websocket:
                    self.ws = websocket
                    self.connected = True
                    self.app.update_status("Connected. Bring the target window to the front, then press Capture on your phone.")
                    while True:
                        command = json.loads(websocket.recv())
                        self.handle(command)
            except httpx.HTTPStatusError as exc:
                self.app.update_status("Server rejected connection: " + str(exc)[:130])
                self.app.connecting = False
                return
            except Exception as exc:
                self.app.update_status("Disconnected: " + str(exc)[:130] + ". Retrying in 5 seconds.")
            finally:
                self.ws = None
                self.connected = False
            time.sleep(5)

    def handle(self, command: dict) -> None:
        kind = command.get("type")
        if kind == "stop":
            self.local_stop()
            return
        if kind == "capture":
            self.stop_event.clear()
            self.current_job = command.get("job_id")
            threading.Thread(target=self.capture, args=(self.current_job,), daemon=True).start()
        elif kind == "fill" and command.get("job_id") == self.current_job:
            threading.Thread(target=self.fill, args=(command,), daemon=True).start()
        elif kind == "type":
            threading.Thread(target=self.type_manual, args=(command,), daemon=True).start()

    def capture(self, job_id: str) -> None:
        try:
            self.app.update_status("Capturing screen")
            hwnd = USER32.GetForegroundWindow()
            if not hwnd:
                raise RuntimeError("No active window")
            bounds = virtual_screen_bounds()
            image = ImageGrab.grab(all_screens=True)
            if image.size != bounds[2:]:
                raise RuntimeError("Captured desktop geometry does not match Windows display geometry")
            if is_blank_capture(image):
                raise RuntimeError("Capture returned a blank or protected screen")
            if image.mode != "RGB":
                image = image.convert("RGB")
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=84, optimize=True)
            jpeg = output.getvalue()
            if len(jpeg) > 10_000_000:
                raise RuntimeError("Screenshot is too large; reduce screen resolution")
            self.snapshot = {"job_id": job_id, "hwnd": hwnd, "bounds": bounds, "taken": time.monotonic()}
            if not self.stop_event.is_set():
                self.send({"type": "screenshot", "job_id": job_id, "jpeg": base64.b64encode(jpeg).decode("ascii")})
                self.app.update_status("Screenshot sent. Waiting for answers.")
        except Exception as exc:
            self.send({"type": "error", "job_id": job_id, "message": str(exc)})
            self.app.update_status("Capture failed: " + str(exc))

    def snapshot_valid(self, job_id: str) -> bool:
        s = self.snapshot
        return bool(s and s["job_id"] == job_id and time.monotonic() - s["taken"] < 90 and
                    USER32.GetForegroundWindow() == s["hwnd"] and
                    virtual_screen_bounds() == s["bounds"])

    def point(self, target: dict) -> tuple[int, int]:
        return point_from_relative(target, self.snapshot["bounds"])

    def fill(self, command: dict) -> None:
        job_id = command["job_id"]
        results = []
        try:
            if not self.snapshot_valid(job_id):
                raise RuntimeError("Target window changed or capture expired; answers remain on phone")
            for answer in command.get("answers", [])[:20]:
                if self.stop_event.is_set():
                    raise RuntimeError("Stopped")
                if not self.snapshot_valid(job_id):
                    raise RuntimeError("Target window changed; stopped before next answer")
                try:
                    if answer.get("kind") == "text" and answer.get("target") and answer.get("text"):
                        click(*self.point(answer["target"]))
                        time.sleep(0.15)
                        if USER32.GetForegroundWindow() != self.snapshot["hwnd"]:
                            raise RuntimeError("Focus changed after click")
                        replace_field(answer["text"], self.stop_event)
                    elif answer.get("kind") in {"single", "multi"}:
                        points = answer.get("option_targets", [])
                        if len(points) != len(answer.get("choices", [])):
                            raise RuntimeError("Choice target is incomplete")
                        selected = answer.get("currently_selected")
                        if answer.get("kind") == "multi" and (not isinstance(selected, list) or len(selected) != len(points)):
                            raise RuntimeError("Checkbox state is uncertain")
                        for index, target in enumerate(points):
                            if answer.get("kind") == "multi" and selected[index]:
                                continue
                            if self.stop_event.is_set() or not self.snapshot_valid(job_id):
                                raise RuntimeError("Stopped or target window changed")
                            click(*self.point(target))
                            time.sleep(0.2)
                    else:
                        raise RuntimeError("No safe target")
                    results.append({"id": answer.get("id"), "status": "entered"})
                except Exception as exc:
                    results.append({"id": answer.get("id"), "status": "failed", "reason": str(exc)[:100]})
                    break
            message = f"Entered {sum(x['status'] == 'entered' for x in results)} answer(s). Check the screen before submitting."
            if results and results[-1]["status"] == "failed":
                message = "Stopped at a field that could not be filled. Answers are on your phone."
        except Exception as exc:
            message = str(exc)
        self.send({"type": "fill_result", "job_id": job_id, "message": message, "results": results})
        self.app.update_status(message)

    def type_manual(self, command: dict) -> None:
        try:
            if not self.snapshot_valid(command.get("job_id")):
                raise RuntimeError("Focus the original target window and capture again if it changed")
            if self.stop_event.is_set():
                raise RuntimeError("Stopped")
            replace_field(str(command.get("text", "")), self.stop_event)
            self.app.update_status("Answer typed into focused field")
        except Exception as exc:
            self.app.update_status("Could not type answer: " + str(exc))


class Window:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("AICanDo — Computer")
        self.root.geometry("560x310")
        self.root.minsize(470, 280)
        self.root.configure(bg="#f5f5f1")
        data = settings()
        self.url = tk.StringVar(value=data.get("server_url", "http://127.0.0.1:8765"))
        self.key = tk.StringVar(value=data.get("enrollment_key", ""))
        self.status = tk.StringVar(value="Enter server details and connect")
        self.code = tk.StringVar(value="—")
        self.agent = Agent(self)
        self.connecting = False
        frame = ttk.Frame(self.root, padding=22)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="AICanDo", font=("Segoe UI", 19, "bold")).pack(anchor="w")
        ttk.Label(frame, text="Server URL").pack(anchor="w", pady=(15, 0))
        ttk.Entry(frame, textvariable=self.url).pack(fill="x")
        ttk.Label(frame, text="Enrollment key").pack(anchor="w", pady=(9, 0))
        ttk.Entry(frame, textvariable=self.key, show="•").pack(fill="x")
        actions = ttk.Frame(frame)
        actions.pack(fill="x", pady=13)
        ttk.Button(actions, text="Connect", command=self.connect).pack(side="left")
        ttk.Button(actions, text="Stop actions", command=self.agent.local_stop).pack(side="left", padx=10)
        ttk.Label(frame, text="Phone pairing code", font=("Segoe UI", 10)).pack(anchor="w")
        ttk.Label(frame, textvariable=self.code, font=("Consolas", 24, "bold")).pack(anchor="w")
        ttk.Label(frame, textvariable=self.status, wraplength=490).pack(anchor="w", pady=8)
        if self.key.get():
            self.root.after(400, self.connect)

    def update_status(self, text: str) -> None:
        self.root.after(0, lambda: self.status.set(text))

    def update_code(self, value: str) -> None:
        self.root.after(0, lambda: self.code.set(value))

    def connect(self) -> None:
        if self.agent.connected or self.connecting:
            return
        self.connecting = True
        threading.Thread(target=self.agent.run, args=(self.url.get().strip().rstrip("/"), self.key.get().strip()), daemon=True).start()

    def mainloop(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    Window().mainloop()
