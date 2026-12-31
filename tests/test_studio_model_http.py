"""End-to-end Studio HTTP framing with a loopback simulator. Never contacts providers."""

import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from PIL import Image

from pixcull import studio
from pixcull import studio_assistant as assistant
from pixcull import studio_models as models
from pixcull import studio_profiles as profiles


def _prompt(body, protocol):
    if protocol == "gemini":
        parts = body["contents"][0]["parts"]
        return parts[0]["text"] if len(parts) == 1 else parts[1]["inlineData"]["data"]
    if protocol == "responses":
        value = body["input"]
        if isinstance(value, str):
            return value
        return value[0]["content"][1]["image_url"].split(",")[1]
    msg = body["messages"][-1]
    if "images" in msg:
        return msg["images"][0]
    if isinstance(msg["content"], str):
        return msg["content"]
    image = msg["content"][1]
    if protocol == "anthropic":
        return image["source"]["data"]
    return image["image_url"]["url"].split(",")[1]


def _response(protocol, intent):
    text = json.dumps({"intent": intent})
    if protocol == "gemini":
        return {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]}
    if protocol == "responses":
        return {
            "status": "completed",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
        }
    if protocol == "anthropic":
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}
    if protocol == "ollama":
        return {"done": True, "message": {"content": text}}
    return {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}


@pytest.mark.parametrize("protocol", models.PROTOCOLS)
def test_loopback_probes_translation_and_revocation(tmp_path, monkeypatch, protocol):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path)
    monkeypatch.setattr(profiles, "_vault", lambda: None)
    requests = []
    prompts = dict(assistant.PROBES)
    prompts["verificar entrega"] = "delivery"

    class LocalModel(BaseHTTPRequestHandler):
        def reply(self, packet):
            raw = json.dumps(packet).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            requests.append(("list", self.path, b""))
            if protocol == "ollama":
                return self.reply({"models": [{"name": "local-test"}]})
            if protocol == "gemini":
                return self.reply(
                    {
                        "models": [
                            {
                                "name": "models/local-test",
                                "supportedGenerationMethods": ["generateContent"],
                            }
                        ]
                    }
                )
            self.reply({"data": [{"id": "local-test"}]})

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            content = _prompt(json.loads(raw), protocol)
            if content in prompts:
                answer = prompts[content]
            else:
                image = base64.b64decode(content, validate=True)
                with Image.open(io.BytesIO(image)) as sample:
                    assert (
                        sample.size == (256, 128)
                        and sample.format == "PNG"
                        and not sample.getexif()
                    )
                    answer = "left" if sample.getpixel((50, 50))[0] > 180 else "right"
            requests.append((answer, self.path, raw))
            self.reply(_response(protocol, answer))

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), LocalModel) as server:
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        thread.start()
        try:
            cfg = {
                "protocol": protocol,
                "endpoint": f"http://127.0.0.1:{server.server_port}/api",
                "role": "both",
                "model": "local-test",
                "requestLimit": 2,
                "budget": {"currency": "CNY", "perCall": 10, "daily": 100},
            }

            def command(action, **extra):
                return studio.command(
                    dict(
                        action=action,
                        config=cfg,
                        id="synthetic-project",
                        photos=["never-send.jpg"],
                        **extra,
                    )
                )

            cfg = command("saveModel")["profiles"][0]
            with pytest.raises(ValueError, match="合成"):
                command("checkVision")
            assert not requests
            assert command("listModels")["models"] == ["local-test"]
            assert command("checkVision", allowSynthetic=True)["passed"] == 2
            check = command("checkModel")
            assert check["passed"] == 4
            kwargs = {"handle": check["handle"], "prompt": "verificar entrega"}
            preview = command("modelPreview", **kwargs, task="deliver")
            assert preview["protocol"] == protocol and preview["method"] == "POST"
            assert len(requests) == 7
            assert command("translate", **kwargs, task="deliver", receipt=preview["receipt"]) == {
                "command": "核对成品"
            }
            assert json.loads(requests[-1][2]) == preview["body"]
            assert preview["url"] == f"http://127.0.0.1:{server.server_port}" + requests[-1][1]
            record = command("modelStats", handle=check["handle"])["pool"]
            assert record["requests"] == 7 and record["costs"] == {"CNY": 70}
            assert {key: row["requests"] for key, row in record["tasks"].items()} == {
                "check": 4,
                "vision": 2,
                "deliver": 1,
            }
            assert command("modelBudget")["budget"]["used"] == 70
            command("removeModel")
            with pytest.raises(ValueError, match="失效"):
                command("translate", **kwargs)
            assert len(requests) == 8
            assert {x[0] for x in requests[1:3]} == {"left", "right"}
            assert [x[0] for x in requests[3:]] == list(prompts.values())
            assert all(
                b"synthetic-project" not in raw and b"never-send" not in raw
                for _, _, raw in requests
            )
        finally:
            server.shutdown()
            thread.join()
