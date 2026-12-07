import importlib
import io
import time

from fastapi.testclient import TestClient
from PIL import Image


server = importlib.import_module("server.app")


def test_answer_parser_rejects_invalid_targets_and_keeps_choices():
    answers = server.parse_answers('{"answers":[{"kind":"multi","question":"Pick two","choices":["A","C"],"option_targets":[{"x":0.1,"y":0.2},{"x":2,"y":0.3}],"currently_selected":[false,true]}]}')
    assert answers[0]["choices"] == ["A", "C"]
    assert len(answers[0]["option_targets"]) == 1
    assert answers[0]["currently_selected"] == [False, True]


def test_phone_pair_capture_and_result(monkeypatch):
    async def fake_analyze(device, job_id, jpeg):
        assert jpeg.startswith(b"\xff\xd8")
        device.job["answers"] = [{"id": "answer-1", "kind": "text", "question": "1 + 1", "text": "2", "choices": [], "target": None, "option_targets": [], "currently_selected": None, "note": ""}]
        device.job["status"] = "done"
        device.job["message"] = "Answers ready"

    monkeypatch.setattr(server, "analyze", fake_analyze)
    server.devices.clear()
    server.sessions.clear()
    with TestClient(server.app) as phone:
        response = phone.post("/api/register", json={"name": "Test PC"}, headers={"x-enrollment-key": server.ENROLLMENT_KEY})
        assert response.status_code == 200
        identity = response.json()
        assert phone.post("/api/pair", json={"code": identity["pairing_code"]}).status_code == 200
        assert phone.get("/api/state").json()["device"] == "Test PC"
        with phone.websocket_connect(f"/ws/agent/{identity['device_id']}", headers={"Authorization": "Bearer " + identity["device_token"]}) as computer:
            assert phone.get("/api/state").json()["connected"] is True
            response = phone.post("/api/capture", json={"mode": "assist"})
            assert response.status_code == 200
            command = computer.receive_json()
            assert command["type"] == "capture"
            image = Image.new("RGB", (40, 30), "white")
            output = io.BytesIO()
            image.save(output, format="JPEG")
            import base64
            computer.send_json({"type": "screenshot", "job_id": command["job_id"], "jpeg": base64.b64encode(output.getvalue()).decode()})
            for _ in range(30):
                state = phone.get("/api/state").json()
                if state["status"] == "done":
                    break
                time.sleep(0.02)
            assert state["status"] == "done"
            assert state["answers"][0]["text"] == "2"
            assert phone.get("/api/screenshot").content.startswith(b"\xff\xd8")
            assert phone.post("/api/type", json={"answer_id": "answer-1"}).status_code == 200
            assert computer.receive_json()["type"] == "type"
            assert phone.post("/api/stop").status_code == 200
            assert computer.receive_json()["type"] == "stop"
