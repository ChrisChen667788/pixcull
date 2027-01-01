"""Studio API contracts. No external network or real credential store."""

import json

import pytest

from pixcull import studio
from pixcull import studio_assistant as assistant
from pixcull import studio_models as models
from pixcull import studio_profiles as profiles

BASE = {
    "endpoint": "https://provider.invalid/v1",
    "model": "example",
    "secret": "synthetic-test-input",
}


@pytest.fixture(autouse=True)
def private_root(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path)
    monkeypatch.setattr(profiles, "_vault", lambda: None)


def call(action, config=None, **extra):
    if action in ("checkModel", "probe"):
        extra.setdefault("allowSynthetic", True)
    return studio.command({"action": action, "config": config or BASE, **extra})


@pytest.mark.parametrize("protocol", models.PROTOCOLS)
def test_wire_contract_through_studio(monkeypatch, protocol):
    requests = []
    answer = json.dumps({"intent": "eyes"})
    secret = BASE["secret"]

    class Wire:
        status = 200

        def __init__(self, host, port, timeout):
            assert host == "provider.invalid" and 0 < timeout <= 30

        def request(self, verb, path, payload, headers):
            assert secret not in path and (not payload or secret.encode() not in payload)
            requests.append((verb, path, payload, headers))

        def getresponse(self):
            return self

        def read(self, n):
            verb, path, payload, headers = requests[-1]
            header = {"gemini": "x-goog-api-key", "anthropic": "x-api-key", "azure": "api-key"}.get(
                protocol, "Authorization"
            )
            assert headers[header] == ("Bearer " if header == "Authorization" else "") + secret
            assert len([v for v in headers.values() if secret in v]) == 1
            if verb == "GET":
                assert payload is None
                if protocol == "gemini":
                    assert path.startswith("/v1/models?pageSize=")
                    packet = {
                        "models": [
                            {
                                "name": "models/example",
                                "supportedGenerationMethods": ["generateContent"],
                            },
                            {"name": "models/embedding"},
                        ]
                    }
                elif protocol == "ollama":
                    assert path == "/v1/tags"
                    packet = {"models": [{"name": "example"}]}
                else:
                    assert path.split("?")[0] == "/v1/models"
                    packet = {
                        "data": [{"id": x} for x in ["example", "example", "<script>", secret]]
                    }
            else:
                assert verb == "POST"
                body = json.loads(payload)
                assert b"private-client.jpg" not in payload
                if protocol == "gemini":
                    assert path == "/v1/models/example:generateContent"
                    assert body["generationConfig"]["responseMimeType"] == "application/json"
                    prompt = body["contents"][0]["parts"][0]["text"]
                    packet = {
                        "candidates": [
                            {"finishReason": "STOP", "content": {"parts": [{"text": answer}]}}
                        ]
                    }
                elif protocol == "responses":
                    assert path == "/v1/responses" and body["store"] is False
                    assert body["text"]["format"]["schema"] == assistant.SCHEMA
                    prompt = body["input"]
                    packet = {
                        "status": "completed",
                        "output": [
                            {"type": "reasoning"},
                            {
                                "type": "message",
                                "content": [{"type": "output_text", "text": answer}],
                            },
                        ],
                    }
                else:
                    prompt = body["messages"][-1]["content"]
                    if protocol == "anthropic":
                        assert (
                            path == "/v1/messages" and headers["anthropic-version"] == "2023-06-01"
                        )
                        assert body["system"] == assistant.SYSTEM
                        packet = {
                            "stop_reason": "end_turn",
                            "content": [{"type": "text", "text": answer}],
                        }
                    elif protocol == "ollama":
                        assert path == "/v1/chat" and body["format"] == assistant.SCHEMA
                        assert not body["stream"] and not body["think"]
                        packet = {"done": True, "message": {"content": answer}}
                    else:
                        assert path == "/v1/chat/completions"
                        if protocol == "plain":
                            assert "response_format" not in body
                        elif protocol == "json":
                            assert body["response_format"] == {"type": "json_object"}
                        else:
                            assert body["response_format"]["json_schema"]["strict"]
                        packet = {"choices": [{"message": {"content": answer}}]}
                packet = json.loads(
                    json.dumps(packet).replace("eyes", dict(assistant.PROBES)[prompt])
                )
            return json.dumps(packet).encode()

        def close(self):
            pass

    monkeypatch.setattr("http.client.HTTPSConnection", Wire)
    cfg = {**BASE, "protocol": protocol}
    assert call("listModels", cfg)["models"] == ["example"]
    result = call("checkModel", cfg, photos=["private-client.jpg"])
    assert result["passed"] == 4 and len(result["checks"]) == 4 and len(requests) == 5
    assert secret not in json.dumps(result)
    call("forget", handle=result["handle"])


@pytest.mark.parametrize("preset", models.PRESETS, ids=lambda p: p[0])
def test_preset_routes(preset):
    key, _, _, url, protocol = preset
    cfg = models.settings(
        {**BASE, "preset": key, "protocol": protocol, "endpoint": url or BASE["endpoint"]}
    )
    route, body = models._body(cfg, assistant.SYSTEM, "test", assistant.SCHEMA)
    assert route.startswith("/") and protocol in models.PROTOCOLS
    if key == "deepseek":
        assert body["thinking"] == {"type": "disabled"}
    if url:
        with pytest.raises(models.ModelError):
            models.settings({**cfg, "endpoint": BASE["endpoint"]})


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "https://u:p@a.b",
        "https://evil:99999",
        "https://user@localhost/v1",
        "https://x.com/#x",
        "https://foo.com/../bar",
        "https://x.com?key=bad",
        "https://example.org\\@host",
    ],
)
def test_reject_endpoint_before_network(url):
    with pytest.raises(models.ModelError):
        call("listModels", {**BASE, "endpoint": url})


@pytest.mark.parametrize("code", [302, 400, 401, 402, 403, 404, 429, 503])
def test_no_redirect_retry_or_error_echo(monkeypatch, code):
    class Refused:
        status = code
        calls = 0

        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args):
            Refused.calls += 1

        def getresponse(self):
            return self

        def read(self, n):
            return BASE["secret"].encode()

        def close(self):
            pass

    monkeypatch.setattr("http.client.HTTPSConnection", Refused)
    report = call("checkModel")
    assert str(code) in report["error"] and "handle" not in report
    assert BASE["secret"] not in json.dumps(report) and Refused.calls == 1


def test_reject_ambiguous_response(monkeypatch):
    for content in [
        '{"intent":"eyes","intent":"blur"}',
        '{"intent":"eyes","cmd":"other"}',
        "{}",
        '{"intent":"delete"}',
        "plain text",
    ]:
        monkeypatch.setattr(
            models,
            "_request",
            lambda *args, content=content: {"choices": [{"message": {"content": content}}]},
        )
        report = call("checkModel")
        assert not report["passed"] and "handle" not in report
    probes = dict(assistant.PROBES)
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: "all" if "Delete" in p else probes[p])
    report = call("checkModel")
    assert report["passed"] == 3 and not report["checks"][-1]["ok"] and "handle" not in report


class Vault:
    def __init__(self):
        self.data = {}

    def get_password(self, service, account):
        return self.data.get((service, account))

    def set_password(self, service, account, value):
        self.data[service, account] = value

    def delete_password(self, service, account):
        del self.data[service, account]


def test_persistence_rotation_and_revocation(monkeypatch, tmp_path):
    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: dict(assistant.PROBES)[p])
    first = call("saveModel", dict(BASE, stored=True))["profiles"][0]
    second = call("saveModel", dict(BASE, model="other"))["profiles"][1]
    cfg = profiles.resolve(tmp_path, first)
    assert cfg["secret"] == BASE["secret"]
    assert not profiles.resolve(tmp_path, second)["secret"]
    assert len(vault.data) == 1
    for changes in [
        {"endpoint": "https://different.invalid"},
        {"protocol": "json"},
        {"model": "other"},
    ]:
        with pytest.raises(ValueError):
            call("listModels", first | changes)
    assert BASE["secret"] not in json.dumps(call("modelProfiles"))
    assert BASE["secret"] not in (tmp_path / "models.json").read_text()
    handle = call("checkModel", first)["handle"]
    assert call("modelSession", handle=handle)["valid"]
    updated = call("saveModel", first | {"secret": "synthetic-replacement"})["profiles"][0]
    assert list(vault.data.values()) == ["synthetic-replacement"]
    assert not call("modelSession", handle=handle)["valid"]
    with pytest.raises(ValueError):
        call("removeModel", first)
    handle = call("checkModel", updated)["handle"]
    unbound = call("removeKey", updated)["profiles"][0]
    assert not vault.data and not unbound["stored"]
    assert not call("modelSession", handle=handle)["valid"]
    assert call("removeModel", unbound)["profiles"] == [second]


def test_offline_vault_never_falls_back_to_plaintext(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="系统密钥库"):
        call("saveModel", dict(BASE, stored=True))
    assert not (tmp_path / "models.json").exists()
    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)

    def fail(*args):
        raise OSError

    monkeypatch.setattr(studio, "_write", fail)
    with pytest.raises(ValueError):
        call("saveModel", dict(BASE, stored=True))
    assert not vault.data


def test_save_checked_draft_cannot_move_key_or_renew_authority(monkeypatch, tmp_path):
    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: dict(assistant.PROBES)[p])
    handle = call("checkModel")["handle"]
    expiry = assistant._sessions[handle]["expires"]
    draft = {**BASE, "secret": "", "stored": True}
    with pytest.raises(ValueError):
        call("saveModel", draft | {"endpoint": "https://different.invalid"}, handle=handle)
    with pytest.raises(ValueError):
        call("saveModel", draft, handle=handle, id="other")
    assert not vault.data
    result = call("saveModel", draft, handle=handle)
    assert result["attached"] and assistant._sessions[handle]["expires"] == expiry
    row = result["profiles"][0]
    assert profiles.resolve(tmp_path, row)["secret"] == BASE["secret"]
    with pytest.raises(ValueError):
        call("saveModel", draft, handle=handle)
    call("removeModel", row)
    assert not vault.data and not call("modelSession", handle=handle)["valid"]


def test_locked_vault_preserves_record_and_failed_disk_write_restores_key(monkeypatch, tmp_path):
    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    row = call("saveModel", dict(BASE, stored=True))["profiles"][0]
    with monkeypatch.context() as m:
        m.setattr(profiles, "_vault", lambda: None)
        with pytest.raises(ValueError, match="系统密钥库"):
            call("removeKey", row)

    def fail(*args):
        raise OSError

    monkeypatch.setattr(studio, "_write", fail)
    with pytest.raises(ValueError):
        call("saveModel", row | {"secret": "test-replacement"})
    assert call("modelProfiles")["profiles"] == [row]
    assert profiles.resolve(tmp_path, row)["secret"] == BASE["secret"]
    assert len(vault.data) == 1


@pytest.mark.parametrize("protocol", models.PROTOCOLS)
def test_generated_only_vision_probes(monkeypatch, protocol):
    import base64
    import io

    from PIL import Image

    outgoing = []
    monkeypatch.setattr(assistant.secrets, "randbelow", lambda _: 1)

    def send(cfg, route, body):
        outgoing.append(body)
        raw = json.dumps(body)
        assert BASE["secret"] not in raw and "customer.raw" not in raw
        if protocol == "gemini":
            data = body["contents"][0]["parts"][1]["inlineData"]["data"]
        elif protocol == "anthropic":
            data = body["messages"][0]["content"][1]["source"]["data"]
        elif protocol == "responses":
            assert body["store"] is False
            data = body["input"][0]["content"][1]["image_url"].split(",")[1]
        elif protocol == "ollama":
            data = body["messages"][-1]["images"][0]
        else:
            data = body["messages"][-1]["content"][1]["image_url"]["url"].split(",")[1]
        im = Image.open(io.BytesIO(base64.b64decode(data)))
        assert im.size == (256, 128) and not im.getexif()
        return "right" if im.getpixel((195, 60))[0] > 128 else "left"

    monkeypatch.setattr(models, "_request", send)
    monkeypatch.setattr(models, "_answer", lambda protocol, answer: json.dumps({"intent": answer}))
    config = BASE | {"protocol": protocol, "role": "vision"}
    with pytest.raises(ValueError, match="合成"):
        call("checkVision", config)
    with pytest.raises(ValueError, match="识图"):
        call("checkModel", config)
    with pytest.raises(ValueError, match="识图"):
        call("checkVision", BASE, allowSynthetic=True)
    assert not outgoing
    result = call("checkVision", config, allowSynthetic=True, images=["customer.raw"])
    assert len(outgoing) == 2 and result["passed"] == 2 and "handle" not in result


def test_request_limit_is_server_enforced_and_persists(monkeypatch):
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: dict(assistant.PROBES).get(p, "eyes"))
    for limit in (0, True, 2.5, 21):
        with pytest.raises(ValueError):
            call("saveModel", BASE | {"requestLimit": limit})
    cfg = BASE | {"requestLimit": 1, "role": "both"}
    record = call("saveModel", cfg)["profiles"][0]
    assert record["requestLimit"] == 1 and record["role"] == "both"
    with pytest.raises(ValueError):
        call("checkModel", record | {"requestLimit": 20})
    h = call("checkModel", record | {"secret": BASE["secret"]})["handle"]
    assert call("modelSession", handle=h)["remaining"] == 1
    with pytest.raises(ValueError):
        call("translate", handle=h, prompt="show eyes", id="another")
    assert call("translate", handle=h, prompt="show eyes")["command"] == assistant.ACTIONS["eyes"]
    assert h not in assistant._sessions
    assert not call("modelSession", handle=h)["valid"]
    with pytest.raises(ValueError):
        call("translate", handle=h, prompt="show eyes")
    call("forget", handle=h)


BUDGET = {"currency": "CNY", "daily": 500, "perCall": 100}


def test_estimate_counts_checks_and_does_not_renew_on_save(tmp_path, monkeypatch):
    seen = []

    def inference(cfg, prompt):
        seen.append(prompt)
        return dict(assistant.PROBES).get(prompt, "eyes")

    monkeypatch.setattr(assistant, "_query", inference)
    cfg = BASE | {"budget": BUDGET}
    checked = call("checkModel", cfg)
    assert checked["remaining"] == 1 and len(seen) == 4
    saved = call("saveModel", cfg, handle=checked["handle"])["profiles"][0]
    assert saved["budget"] == BUDGET
    with pytest.raises(ValueError, match="预算已改变"):
        call("checkModel", saved | {"budget": None})
    call("translate", handle=checked["handle"], prompt="blink")
    assert call("modelBudget", cfg)["budget"]["used"] == 500
    with pytest.raises(ValueError, match="预算不足"):
        call("checkModel", cfg)
    assert len(seen) == 5
    assert call("modelBudget", cfg | {"model": "other"})["budget"]["used"] == 0
    contents = (tmp_path / "model-budget.sqlite3").read_bytes()
    for private in (BASE["secret"], BASE["endpoint"], BASE["model"], "blink"):
        assert private.encode() not in contents


def test_error_and_vision_consume_prepaid_allowance(monkeypatch):
    def failure(*args, **kwargs):
        raise models.ModelError("offline")

    cfg = BASE | {"budget": BUDGET, "role": "both"}
    monkeypatch.setattr(assistant, "_query", failure)
    monkeypatch.setattr(models, "query", failure)
    assert call("checkModel", cfg)["error"] == "offline"
    assert call("checkVision", cfg, allowSynthetic=True)["error"] == "offline"
    assert call("modelBudget", cfg)["budget"]["available"] == 3
    with pytest.raises(ValueError, match="预算不足"):
        call("checkModel", cfg)
    assert call("modelBudget", cfg)["budget"]["available"] == 3


def test_concurrent_estimates_are_atomic(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from pixcull.studio_budget import allowance

    cfg = BASE | {"budget": BUDGET}

    def attempt(_):
        try:
            return allowance(tmp_path, cfg, reserve=True)["available"]
        except models.ModelError as exc:
            assert "预算不足" in str(exc)
            return -1

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(attempt, range(10)))
    assert sorted(results) == [-1] * 5 + list(range(5))
    assert allowance(tmp_path, cfg)["used"] == 500


@pytest.mark.parametrize(
    "change",
    [{"perCall": 0}, {"perCall": True}, {"daily": 99}, {"currency": "XYZ"}, {"daily": 1.5}],
)
def test_invalid_estimate_stops_before_inference(change):
    with pytest.raises(ValueError, match="每日"):
        call("checkModel", BASE | {"budget": BUDGET | change})


def test_unreadable_budget_never_calls_provider(tmp_path, monkeypatch):
    (tmp_path / "model-budget.sqlite3").write_bytes(b"unreadable budget test")
    monkeypatch.setattr(assistant, "_query", lambda *args: pytest.fail("must not send"))
    with pytest.raises(ValueError, match="预算"):
        call("checkModel", BASE | {"budget": BUDGET})


@pytest.mark.parametrize("action", ["removeKey", "removeModel", "saveModel"])
def test_second_studio_revokes_existing_sessions_before_next_request(tmp_path, monkeypatch, action):
    vault = Vault()
    sent = []
    monkeypatch.setattr(profiles, "_vault", lambda: vault)

    def query(cfg, prompt):
        sent.append(prompt)
        return dict(assistant.PROBES).get(prompt, "eyes")

    monkeypatch.setattr(assistant, "_query", query)
    row = call("saveModel", dict(BASE, stored=True))["profiles"][0]
    a, b = (call("checkModel", row)["handle"] for _ in range(2))
    # Emulate a second process updating the shared store with its own session cache.
    profiles.manage(
        tmp_path,
        {"action": action, "config": {**row, "requestLimit": 1}},
        studio._write,
        lambda *_: None,
    )
    with pytest.raises(ValueError, match="失效"):
        call("translate", handle=a, prompt="find eyes")
    assert len(sent) == 2 * len(assistant.PROBES)
    assert not call("modelSession", handle=b)["valid"]
    assert a not in assistant._sessions and b not in assistant._sessions


def test_profile_changed_during_last_request_discards_result(tmp_path, monkeypatch):
    row = call("saveModel", dict(BASE, requestLimit=1))["profiles"][0]

    def query(cfg, prompt):
        if prompt in dict(assistant.PROBES):
            return dict(assistant.PROBES)[prompt]
        profiles.manage(
            tmp_path, {"action": "removeModel", "config": row}, studio._write, lambda *_: None
        )
        return "delivery"

    monkeypatch.setattr(assistant, "_query", query)
    handle = call("checkModel", row)["handle"]
    with pytest.raises(ValueError, match="失效"):
        call("translate", handle=handle, prompt="verificar entrega")
    assert handle not in assistant._sessions


def test_session_bound_to_account_and_project(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: dict(assistant.PROBES)[p])
    handle = call("checkModel", id="one")["handle"]
    for root, project in [(tmp_path / "alternate", "one"), (tmp_path, "other")]:
        monkeypatch.setattr(studio, "_base", lambda root=root: root)
        assert not call("modelSession", id=project, handle=handle)["valid"]
        with pytest.raises(ValueError, match="失效"):
            call("translate", id=project, handle=handle, prompt="find eyes")
        call("forget", id=project, handle=handle)
    assert call("modelSession", id="one", handle=handle)["valid"]
    call("forget", id="one", handle=handle)
    assert handle not in assistant._sessions


def test_model_list_ignores_late_result_from_old_configuration(tmp_path, monkeypatch):
    row = call("saveModel", BASE)["profiles"][0]

    def fetch(cfg):
        profiles.manage(
            tmp_path, {"action": "removeModel", "config": row}, studio._write, lambda *_: None
        )
        return {"models": ["obsolete"], "partial": False}

    monkeypatch.setattr(assistant, "models", fetch)
    with pytest.raises(ValueError, match="已更改"):
        call("listModels", row)


def test_last_failed_request_also_releases_session(monkeypatch):
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: dict(assistant.PROBES)[p])
    handle = call("checkModel", {**BASE, "requestLimit": 1})["handle"]

    def unavailable(cfg, prompt):
        raise models.ModelError("请求失败")

    monkeypatch.setattr(assistant, "_query", unavailable)
    with pytest.raises(models.ModelError, match="请求失败"):
        call("translate", handle=handle, prompt="verificar entrega")
    assert handle not in assistant._sessions


def test_copied_profile_cannot_load_or_remove_original_key(tmp_path, monkeypatch):
    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    row = call("saveModel", dict(BASE, stored=True))["profiles"][0]
    copy = tmp_path / "different-user"
    copy.mkdir()
    (copy / "models.json").write_bytes((tmp_path / "models.json").read_bytes())
    monkeypatch.setattr(studio, "_base", lambda: copy)
    for action in ("verifyModelKey", "listModels", "checkModel"):
        with pytest.raises(models.ModelError) as error:
            call(action, row)
        assert error.value.code == "vault_missing"
    assert call("removeKey", row)["profiles"][0]["stored"] is False
    assert profiles.resolve(tmp_path, row)["secret"] == BASE["secret"]


def test_check_vault_is_local_read_only_and_does_not_reveal_key(tmp_path, monkeypatch):
    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    monkeypatch.setattr(assistant, "_query", lambda *_: pytest.fail("unexpected inference"))
    row = call("saveModel", dict(BASE, stored=True))["profiles"][0]
    file = tmp_path / "models.json"
    before = file.read_bytes()
    with monkeypatch.context() as m:

        def locked(*_):
            raise OSError(BASE["secret"])

        m.setattr(vault, "get_password", locked)
        with pytest.raises(models.ModelError) as error:
            call("verifyModelKey", row)
        assert error.value.code == "vault_locked"
        assert BASE["secret"] not in str(error.value)
    assert call("verifyModelKey", row) == {"accessible": True}
    assert file.read_bytes() == before
    new = call("removeKey", row)["profiles"][0]
    with pytest.raises(models.ModelError) as error:
        call("verifyModelKey", row)
    assert error.value.code == "profile_changed"
    with pytest.raises(models.ModelError) as error:
        call("verifyModelKey", new | {"secret": BASE["secret"]})
    assert error.value.code == "vault_missing"


def test_simultaneous_profile_writes_in_separate_processes(tmp_path):
    """Hold a write open between version validation and atomic replacement."""
    import subprocess
    import sys
    import time

    row = call("saveModel", BASE)["profiles"][0]
    script = """
import sys,time
from pathlib import Path
from pixcull import studio, studio_profiles as profiles
root = Path(sys.argv[1])
row = profiles.manage(root, {"action":"modelProfiles"}, None, None)["profiles"][0]
def hold(file,data):
    (root/"started").touch()
    for _ in range(500):
        if (root/"resume").exists():
            break
        time.sleep(.02)
    else:
        raise TimeoutError
    studio._write(file,data)
profiles.manage(root, {"action":"saveModel","config":dict(row,label="other window")},hold,lambda *_:None)
"""
    with subprocess.Popen([sys.executable, "-c", script, str(tmp_path)]) as writer:
        try:
            for _ in range(500):
                if (tmp_path / "started").exists() or writer.poll() is not None:
                    break
                time.sleep(0.02)
            assert (tmp_path / "started").exists()
            with pytest.raises(models.ModelError) as error:
                call("saveModel", row | {"label": "local draft"})
            assert error.value.code == "profile_busy"
        finally:
            (tmp_path / "resume").touch()
        assert writer.wait(timeout=10) == 0
    with pytest.raises(models.ModelError) as error:
        call("saveModel", row | {"label": "local draft"})
    assert error.value.code == "profile_changed"
    updated = call("saveModel", BASE | {"model": "different"})
    assert [x["label"] for x in updated["profiles"]] == ["other window", "different"]


def test_real_loopback_rate_limit_shared_before_budget_and_no_automatic_retry(
    monkeypatch, tmp_path
):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from pixcull import studio_budget

    sent = []

    class LocalHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            sent.append(self.path)
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(429)
            self.send_header("Retry-After", "7")
            self.end_headers()
            self.wfile.write(b"not for display")

        def do_GET(self):
            sent.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data":[{"id":"example"}]}')

        def log_message(self, *args):
            pass

    now = [10000.0]
    monkeypatch.setattr(studio_budget, "_now", lambda: now[0], raising=False)
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cfg = {
                "endpoint": f"http://127.0.0.1:{server.server_port}/v1",
                "model": "example",
                "role": "both",
                "budget": BUDGET,
            }
            report = call("checkModel", cfg)
            assert report["code"] == "rate_limited" and report["retryAfter"] == 7
            assert "not for display" not in json.dumps(report)
            assert len(sent) == 1
            assert call("listModels", cfg)["models"] == ["example"]
            saved = call("saveModel", cfg)["profiles"][0]
            now[0] += 2.25
            with pytest.raises(models.ModelError) as error:
                call("checkVision", saved, allowSynthetic=True)
            assert error.value.retry_after == 5
            with pytest.raises(models.ModelError) as error:
                call("checkModel", {**cfg, "budget": None})
            assert error.value.code == "rate_limited"
            assert call("modelBudget", cfg)["budget"]["used"] == 100
            assert len(sent) == 2
            data = (tmp_path / "model-limits.sqlite3").read_bytes()
            assert b"127.0.0.1" not in data and b"example" not in data
            now[0] += 5
            assert len(sent) == 2
            assert call("checkModel", saved)["code"] == "rate_limited"
            assert len(sent) == 3
            assert call("modelBudget", cfg)["budget"]["used"] == 200
        finally:
            server.shutdown()
            thread.join()


def test_rate_limit_does_not_consume_additional_session_authorizations(monkeypatch):
    def query(cfg, prompt):
        if prompt in dict(assistant.PROBES):
            return dict(assistant.PROBES)[prompt]
        raise models.ModelError("稍后重试", code="rate_limited", retry_after=45)

    monkeypatch.setattr(assistant, "_query", query)
    handle = call("checkModel", dict(BASE, requestLimit=2))["handle"]
    for _ in range(2):
        with pytest.raises(models.ModelError) as error:
            call("translate", handle=handle, prompt="find eyes")
        assert error.value.code == "rate_limited"
        assert call("modelSession", handle=handle)["remaining"] == 1
    call("forget", handle=handle)


@pytest.mark.parametrize(
    "header,delay",
    [
        ("13", 13),
        ("9999999999", 86400),
        ("-1", 30),
        ("0", 1),
        ("", 30),
        ("Fri, 01 Jan 2027 00:00:35 GMT", 35),
        ("invalid", 30),
    ],
)
def test_retry_after_is_bounded(header, delay):
    assert models._retry_after(header, now=1798761600) == delay


def test_session_reservation_reported_tokens_project_isolation_and_no_retry(monkeypatch):
    from pixcull import studio_budget

    packets = []

    def local(cfg, prompt):
        if prompt in dict(assistant.PROBES):
            return dict(assistant.PROBES)[prompt]
        packets.append(prompt)
        cfg["_usage"](750)
        return "eyes"

    monkeypatch.setattr(assistant, "_query", local)
    handle = call("checkModel", id="A")["handle"]
    with pytest.raises(ValueError):
        call("modelCap", id="B", handle=handle, limit=1000, reserve=400)
    call("modelCap", id="A", handle=handle, limit=1000, reserve=400)
    result = call(
        "translate", id="A", handle=handle, prompt="find eyes", usage=True, photos=["NEVER"]
    )
    assert result["usage"]["reservedTokens"] == 750
    assert result["usage"]["reservedCost"] is None
    with pytest.raises(ValueError, match="收紧"):
        call("modelCap", id="A", handle=handle, limit=1001, reserve=300)
    with pytest.raises(ValueError, match="预留不足"):
        call("translate", id="A", handle=handle, prompt="look")
    assert packets == ["find eyes"]
    assert call("modelStats", id="A", handle=handle)["requests"] == 1
    for data in (
        {"usage": {"total_tokens": 11}},
        {"usageMetadata": {"totalTokenCount": 11}},
        {"usage": {"input_tokens": 8, "output_tokens": 3}},
        {"prompt_eval_count": 4, "eval_count": 7},
    ):
        assert studio_budget.reported(data) == 11
    assert studio_budget.reported({"usage": {"total_tokens": True}}) is None


def test_budget_set_after_use_cannot_hide_reported_or_unreported_calls(monkeypatch):
    def local(cfg, value):
        if value in dict(assistant.PROBES):
            return dict(assistant.PROBES)[value]
        if value == "find eyes":
            cfg["_usage"](700)
        return "eyes"

    monkeypatch.setattr(assistant, "_query", local)
    handle = call("checkModel", id="A")["handle"]
    call("translate", id="A", handle=handle, prompt="find eyes")
    with pytest.raises(ValueError, match="低于"):
        call("modelCap", id="A", handle=handle, limit=500, reserve=400)
    assert call("modelCap", id="A", handle=handle, limit=800, reserve=400)["reservedTokens"] == 700
    with pytest.raises(ValueError, match="预留不足"):
        call("translate", id="A", handle=handle, prompt="find eyes")
    handle = call("checkModel", id="B")["handle"]
    call("translate", id="B", handle=handle, prompt="unreported")
    with pytest.raises(ValueError, match="用量未知"):
        call("modelCap", id="B", handle=handle, limit=500, reserve=400)
    assert call("modelStats", id="B", handle=handle)["cap"] is None


def test_route_receipt_expires_and_never_leaks_extra_fields(monkeypatch):
    calls = []

    def local(cfg, prompt):
        calls.append(prompt)
        return dict(assistant.PROBES).get(prompt, "delivery")

    monkeypatch.setattr(assistant, "_query", local)
    handle = call("checkModel", id="A")["handle"]
    params = {"id": "A", "handle": handle, "prompt": "verificar entrega", "task": "deliver"}
    preview = call("modelPreview", **params, photos=["private.jpg"], selection=[1, 2])
    assert len(calls) == len(assistant.PROBES)
    assert preview["task"] == "deliver"
    assert preview["url"].endswith("/v1/chat/completions")
    assert preview["body"]["messages"][-1] == {"role": "user", "content": "verificar entrega"}
    for forbidden in [handle, "private.jpg", BASE["secret"], "selection", "Authorization"]:
        assert forbidden not in json.dumps(preview)
    for change in (
        {"task": "edit"},
        {"prompt": "another"},
        {"id": "B"},
        {"task": "voice"},
        {"prompt": "IMG-232.jpg"},
        {"prompt": "private@example.com"},
    ):
        with pytest.raises(ValueError):
            call("translate", **(params | change), receipt=preview["receipt"])
    assert len(calls) == len(assistant.PROBES)
    assert call("translate", **params, receipt=preview["receipt"]) == {"command": "核对成品"}
    call("forget", id="A", handle=handle)
    with pytest.raises(ValueError):
        call("modelPreview", **params)


def test_pool_does_not_reset_when_model_handle_or_protocol_changes(monkeypatch):
    used = []

    def local(cfg, prompt):
        cfg["_usage"](10 if prompt in dict(assistant.PROBES) else 35)
        used.append(prompt)
        return dict(assistant.PROBES).get(prompt, "eyes")

    monkeypatch.setattr(assistant, "_query", local)
    price = BUDGET | {"daily": 9000}
    first = call("checkModel", BASE | {"budget": price}, id="A")["handle"]
    alt = BASE | {
        "budget": price,
        "endpoint": "https://PROVIDER.invalid:443/compatible",
        "model": "different",
        "protocol": "json",
    }
    second = call("checkModel", alt, id="A")["handle"]
    plan = call(
        "modelPoolCap", id="A", handle=first, limit=125, reserve=25, money=1000, currency="CNY"
    )
    assert plan["pool"]["reportedTokens"] == 80
    assert plan["pool"]["costs"] == {"CNY": 800}
    call("translate", id="A", handle=second, task="edit", prompt="custom")
    call("forget", id="A", handle=second)
    with pytest.raises(ValueError, match="共享"):
        call("translate", id="A", handle=first, task="edit", prompt="another")
    with pytest.raises(ValueError, match="共享"):
        call("checkModel", alt, id="A")
    assert len(used) == 9
    usage = call("modelStats", id="A", handle=first)
    assert usage["requests"] == 0
    assert usage["pool"]["reservedTokens"] == 115
    assert usage["pool"]["costs"] == {"CNY": 900}
    assert usage["pool"]["tasks"]["edit"]["requests"] == 1
    assert usage["pool"]["tasks"]["check"]["requests"] == 8
    for origin, project in [(alt, "B"), (BASE | {"endpoint": "https://another.invalid/v1"}, "A")]:
        h = call("checkModel", origin, id=project)["handle"]
        assert call("modelStats", id=project, handle=h)["pool"]["requests"] == 4


def test_shared_cost_is_atomic_before_daily_charge_and_unknown_usage(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    entered, release = threading.Event(), threading.Event()
    cfg = BASE | {"budget": BUDGET | {"daily": 2000}}

    def local(config, prompt):
        if prompt in dict(assistant.PROBES):
            return dict(assistant.PROBES)[prompt]
        entered.set()
        assert release.wait(8)
        raise models.ModelError("服务未响应")

    monkeypatch.setattr(assistant, "_query", local)
    one, two = [call("checkModel", cfg, id="A")["handle"] for _ in range(2)]
    money = {"money": 900, "currency": "CNY"}
    with pytest.raises(ValueError, match="追溯"):
        call("modelPoolCap", id="A", handle=one, limit=900, reserve=20, **money)
    assert call("modelStats", id="A", handle=two)["pool"]["money"] is None
    call("modelPoolCap", id="A", handle=one, **money)
    with pytest.raises(ValueError, match="收紧"):
        call("modelPoolCap", id="A", handle=two, currency="CNY", money=901)
    with ThreadPoolExecutor(max_workers=1) as workers:
        first = workers.submit(call, "translate", id="A", handle=one, prompt="test")
        try:
            assert entered.wait(4)
            with pytest.raises(ValueError, match="共享费用"):
                call("translate", id="A", handle=two, prompt="second")
            with pytest.raises(ValueError, match="处理中"):
                call("modelPoolCap", id="A", handle=two, **money)
            assert call("modelStats", id="A", handle=two)["pool"]["pending"] == 1
        finally:
            release.set()
        with pytest.raises(ValueError, match="未响应"):
            first.result()
    summary = call("modelStats", id="A", handle=two)["pool"]
    assert summary["failed"] == 1 and summary["pending"] == 0 and summary["unknown"] == 9
    assert summary["costs"] == {"CNY": 900}
    assert call("modelBudget", cfg)["budget"]["used"] == 900
    # The rejected handle kept all 12 slots. The daily allowance has 11 left after the first call.
    assert assistant._sessions[two]["remaining"] == 12
    assert call("modelSession", id="A", handle=two)["remaining"] == 11
    with pytest.raises(ValueError, match="价格未知"):
        call("checkModel", BASE, id="A")
    assert all(x not in json.dumps(summary) for x in [one, two, BASE["secret"], "second"])


def test_mixed_currency_not_converted_unknown_refuses_cap_and_idle_expiry(monkeypatch):
    from pixcull import studio_usage

    now = [1000.0]
    monkeypatch.setattr(studio_usage, "_clock", lambda: now[0])
    monkeypatch.setattr(assistant, "_query", lambda c, p: dict(assistant.PROBES)[p])
    handles = [
        call("checkModel", BASE | {"budget": BUDGET | {"currency": currency}}, id="xx")["handle"]
        for currency in ("CNY", "USD")
    ]
    report = call("modelStats", id="xx", handle=handles[0])["pool"]
    assert report["costs"] == {"CNY": 400, "USD": 400}
    with pytest.raises(ValueError, match="币种"):
        call("modelPoolCap", id="xx", handle=handles[0], money=5000, currency="CNY")
    more = call("checkModel", BASE, id="xx")["handle"]
    assert call("modelStats", id="xx", handle=more)["pool"]["unpriced"] == 4
    now[0] += 1801
    more = call("checkModel", BASE, id="xx")["handle"]
    assert call("modelStats", id="xx", handle=more)["pool"]["costs"] == {}


@pytest.mark.parametrize("published", [False, True])
def test_key_rotation_recovers_at_catalog_commit(tmp_path, monkeypatch, published):
    class Stop(BaseException):
        """Simulate process exit, bypassing all ordinary exception handlers."""

    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    row = call("saveModel", dict(BASE, stored=True))["profiles"][0]
    replacement = "synthetic-alternative"
    write = studio._write

    def interrupted(file, data):
        if file.name != "models.json" or published:
            write(file, data)
        if file.name == "models.json":
            raise Stop

    with monkeypatch.context() as m:
        m.setattr(studio, "_write", interrupted)
        with pytest.raises(Stop):
            call("saveModel", row | {"secret": replacement})
    current = call("modelProfiles")
    valid = current["profiles"][0]
    expected = replacement if published else BASE["secret"]
    assert profiles.resolve(tmp_path, valid)["secret"] == expected
    ticket = current["keyCleanup"]
    assert ticket and len(vault.data) == 2
    for file in tmp_path.iterdir():
        if file.is_file():
            data = file.read_bytes()
            assert all(s.encode() not in data for s in (replacement, BASE["secret"]))
    with pytest.raises(models.ModelError):
        call("cleanupModelKey", ticket="outdated")
    assert len(vault.data) == 2
    assert call("cleanupModelKey", ticket=ticket) == {"keyCleanup": None}
    assert list(vault.data.values()) == [expected]
    assert call("modelProfiles")["profiles"] == [valid]


def test_credential_store_confirm_write_delete_and_revoke(tmp_path, monkeypatch):
    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: dict(assistant.PROBES)[p])
    with monkeypatch.context() as m:
        m.setattr(vault, "set_password", lambda *a: None)
        with pytest.raises(models.ModelError):
            call("saveModel", dict(BASE, stored=True))
    assert not (tmp_path / "models.json").exists()
    row = call("saveModel", dict(BASE, stored=True))["profiles"][0]
    handle = call("checkModel", row)["handle"]
    with monkeypatch.context() as m:
        m.setattr(vault, "delete_password", lambda *a: None)
        result = call("removeKey", row)
        ticket = result["keyCleanup"]
        assert ticket and not result["profiles"][0]["stored"]
        assert not call("modelSession", handle=handle)["valid"]
        with pytest.raises(models.ModelError):
            call("verifyModelKey", row)
        with pytest.raises(models.ModelError):
            call("cleanupModelKey", ticket=ticket)
        assert call("modelProfiles")["keyCleanup"] == ticket
        with pytest.raises(models.ModelError) as blocked:
            call("saveModel", result["profiles"][0])
        assert blocked.value.code == "cleanup_pending"
    assert call("cleanupModelKey", ticket=ticket) == {"keyCleanup": None}
    assert not vault.data


def test_inherited_secret_is_never_a_profile_label(tmp_path, monkeypatch):
    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    row = call("saveModel", dict(BASE, stored=True))["profiles"][0]
    with pytest.raises(models.ModelError):
        call("saveModel", row | {"label": "model " + BASE["secret"]})
    assert BASE["secret"] not in (tmp_path / "models.json").read_text()
    assert profiles.resolve(tmp_path, row)["secret"] == BASE["secret"]


@pytest.mark.parametrize("protocol", ["anthropic", "gemini"])
def test_model_list_stops_before_next_page_after_revoke(monkeypatch, protocol):
    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    row = call("saveModel", dict(BASE, protocol=protocol, stored=True))["profiles"][0]
    sent = []

    def respond(cfg, route):
        sent.append(route)
        if len(sent) == 1:
            call("removeKey", row)
        if protocol == "gemini":
            return {"models": [], "nextPageToken": "p2"}
        return {"data": [], "has_more": True, "last_id": "p2"}

    monkeypatch.setattr(models, "_request", respond)
    with pytest.raises(models.ModelError) as error:
        call("listModels", row)
    assert error.value.code == "profile_changed" and len(sent) == 1


@pytest.mark.parametrize("protocol", ["anthropic", "gemini"])
@pytest.mark.parametrize("reason", ["repeat", "secret", "malformed", "oversize"])
def test_model_list_stops_on_unusable_cursor(monkeypatch, protocol, reason):
    sent = []

    def respond(cfg, route):
        sent.append(route)
        page = {"repeat": "p2", "secret": cfg["secret"], "malformed": 8, "oversize": "a" * 9000}
        token = page[reason]
        if protocol == "gemini":
            return {
                "models": [{"name": "models/demo", "supportedGenerationMethods": ["generateContent"]}],
                "nextPageToken": token,
            }
        return {"data": [{"id": "demo"}], "has_more": True, "last_id": token}

    monkeypatch.setattr(models, "_request", respond)
    result = call("listModels", BASE | {"protocol": protocol})
    assert result["partial"] and result["models"] == ["demo"]
    assert len(sent) == (2 if reason == "repeat" else 1)
    assert all(BASE["secret"] not in route for route in sent)


@pytest.mark.parametrize("protocol", ["chat", "responses", "ollama", "gemini"])
def test_structured_answer_cannot_also_request_a_tool(monkeypatch, protocol):
    def respond(cfg, route, payload):
        answer = json.dumps({"intent": "eyes"})
        if protocol == "responses":
            return {
                "status": "completed",
                "output": [
                    {"type": "function_call"},
                    {"type": "message", "content": [{"type": "output_text", "text": answer}]},
                ],
            }
        if protocol == "gemini":
            part = {"text": answer, "functionCall": {"name": "unused"}}
            return {"candidates": [{"finishReason": "STOP", "content": {"parts": [part]}}]}
        msg = {"content": answer, "function_call": {"name": "unused"}}
        if protocol == "ollama":
            return {"done": True, "message": msg}
        return {"choices": [{"message": msg}]}

    monkeypatch.setattr(models, "_request", respond)
    with pytest.raises(models.ModelError) as error:
        models.query(models.settings(BASE | {"protocol": protocol}), "test", "test", assistant.SCHEMA)
    assert error.value.code == "invalid_response"


@pytest.mark.parametrize("action", ["saveModel", "removeKey", "removeModel"])
@pytest.mark.parametrize("committed", [False, True])
def test_key_creation_and_removal_recover_only_orphans(tmp_path, monkeypatch, action, committed):
    class PowerLoss(BaseException):
        pass

    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    data = dict(BASE, stored=True)
    if action != "saveModel":
        data = call("saveModel", data)["profiles"][0]
    write = studio._write

    def crash(file, content):
        if file.name != "models.json" or committed:
            write(file, content)
        if file.name == "models.json":
            raise PowerLoss

    with monkeypatch.context() as m:
        m.setattr(studio, "_write", crash)
        with pytest.raises(PowerLoss):
            call(action, data)
    after = call("modelProfiles")
    assert after["keyCleanup"] and len(vault.data) == 1
    with pytest.raises(models.ModelError) as blocked:
        call("saveModel", dict(BASE, stored=True))
    assert blocked.value.code == "cleanup_pending"
    call("cleanupModelKey", ticket=after["keyCleanup"])
    assert call("modelProfiles")["keyCleanup"] is None
    assert not (tmp_path / profiles._PENDING).exists()
    active = committed == (action == "saveModel")
    if active:
        [row] = after["profiles"]
        assert profiles.resolve(tmp_path, row)["secret"] == BASE["secret"]
    else:
        assert not vault.data and not any(row["stored"] for row in after["profiles"])
    with pytest.raises(models.ModelError) as stale:
        call("cleanupModelKey", ticket=after["keyCleanup"])
    assert stale.value.code == "cleanup_changed"


def test_damaged_recovery_note_cannot_drop_active_credential(tmp_path, monkeypatch):
    vault = Vault()
    monkeypatch.setattr(profiles, "_vault", lambda: vault)
    row = call("saveModel", dict(BASE, stored=True))["profiles"][0]
    for pending in (
        b"[]", b"[null,null]", b"not-json",
        json.dumps([profiles._ref(row), profiles._ref(row)]).encode(),
        json.dumps([None, profiles._ref(row) | {"version": "0" * 32}]).encode(),
    ):
        (tmp_path / profiles._PENDING).write_bytes(pending)
        ticket = call("modelProfiles")["keyCleanup"]
        with pytest.raises(models.ModelError):
            call("cleanupModelKey", ticket=ticket)
        assert profiles.resolve(tmp_path, row)["secret"] == BASE["secret"]
        assert len(vault.data) == 1


@pytest.mark.parametrize("prefix", [
    b'"error":{"message":"ignored"},"error":null',
    b'"choices":[{"finish_reason":"length"}]',
    b'"usage":{"total_tokens":100,"total_tokens":0}',
    b'"usage":{"total_tokens":NaN}',
])
def test_reject_ambiguous_provider_packet_before_intent(monkeypatch, prefix):
    class Reply:
        status = 200

        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args):
            pass

        def getresponse(self):
            return self

        def read(self, n):
            message = {"content": json.dumps({"intent": "eyes"})}
            choices = json.dumps([{"message": message, "finish_reason": "stop"}]).encode()
            return b"{" + prefix + b',"choices":' + choices + b"}"

        def close(self):
            pass

    monkeypatch.setattr("http.client.HTTPSConnection", Reply)
    with pytest.raises(models.ModelError) as error:
        models._request(BASE, "/chat/completions", {"model": "example"})
    assert error.value.code == "invalid_response"


def test_equivalent_model_addresses_share_daily_charges_and_waits(tmp_path, monkeypatch):
    from pixcull import studio_budget as ledger

    now = [1000.0]
    monkeypatch.setattr(ledger, "_now", lambda: now[0])
    cfg = BASE | {"budget": BUDGET}
    alias = cfg | {"endpoint": "https://PROVIDER.INVALID.:443/v1"}
    ledger.allowance(tmp_path, alias, reserve=True)
    assert call("modelBudget", cfg)["budget"]["used"] == 100
    ledger._limit(tmp_path, cfg, delay=20)
    ledger._limit(tmp_path, alias, listing=True, delay=8)
    assert call("modelBudget", alias)["waits"] == {"model": 20, "listing": 8}
    now[0] += 9
    assert call("modelBudget", cfg | {"model": "different"})["waits"] == {}
    assert call("modelBudget", alias | {"budget": None})["waits"] == {"model": 11}
    with pytest.raises(models.ModelError, match="11 秒"):
        ledger.allowance(tmp_path, alias, reserve=True)
    assert call("modelBudget", cfg)["budget"]["used"] == 100
    for address in ("https://provider.invalid:8443/v1", "https://provider.invalid/V1"):
        r = call("modelBudget", cfg | {"endpoint": address})
        assert r["budget"]["used"] == 0 and not r["waits"]
    now[0] += 11
    assert not call("modelBudget", cfg)["waits"]


def test_maintenance_retry_after_stops_manual_reprobe_without_daily_charge(monkeypatch):
    requests = []

    class Wire:
        status = 503

        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args):
            requests.append(1)

        def getresponse(self):
            return self

        def getheader(self, name):
            assert name == "Retry-After"
            return "55"

        def close(self):
            pass

    monkeypatch.setattr(models.http.client, "HTTPSConnection", Wire)
    cfg = BASE | {"budget": BUDGET}
    result = call("checkModel", cfg)
    assert result["code"] == "unavailable" and result["retryAfter"] == 55
    with pytest.raises(models.ModelError, match="未发送"):
        call("checkModel", cfg)
    assert requests == [1]
    assert call("modelBudget", cfg)["budget"]["used"] == 100



def test_legacy_spelling_charge_is_carried_forward_once(tmp_path):
    import hashlib
    import sqlite3
    from contextlib import closing

    from pixcull.studio_budget import allowance

    cfg = BASE | {"budget": BUDGET}
    legacy = cfg | {"endpoint": "https://PrOvIdEr.invalid.:443/v1"}
    first = allowance(tmp_path, cfg, reserve=True)
    key = hashlib.sha256(json.dumps([legacy["endpoint"], cfg["model"], "CNY"]).encode()).hexdigest()
    with closing(sqlite3.connect(tmp_path / "model-budget.sqlite3")) as conn, conn:
        conn.execute("INSERT INTO allowance VALUES(?,?,?)", (first["day"], key, 200))
    assert allowance(tmp_path, legacy)["used"] == 300
    assert allowance(tmp_path, cfg, reserve=True)["used"] == 400
    assert allowance(tmp_path, legacy)["available"] == 1


@pytest.mark.parametrize("action", ["checkModel", "probe"])
@pytest.mark.parametrize("value", [None, False, 1, "true"])
def test_remote_command_probes_require_consent_before_key_or_cost(monkeypatch, action, value):
    def unexpected(*args, **kw):
        pytest.fail("remote probe touched credentials or sent before consent")

    monkeypatch.setattr(profiles, "resolve", unexpected)
    monkeypatch.setattr(assistant, "_query", unexpected)
    request = {"action": action, "config": BASE}
    if value is not None:
        request["allowSynthetic"] = value
    with pytest.raises(models.ModelError) as exc:
        studio.command(request)
    assert exc.value.code == "consent_required"


def test_usage_window_tracks_accepted_requests_only_and_resets_after_idle(monkeypatch):
    from pixcull import studio_usage as usage

    tick = [0]
    wall = [1700000000000]
    monkeypatch.setattr(usage, "_clock", lambda: tick[0])
    monkeypatch.setattr(usage, "_wall_ms", lambda: wall[0])
    monkeypatch.setattr(usage, "_BOOKS", {})
    session = {"root": "x", "project": "a", "config": BASE}
    empty = usage.summary(session)
    assert empty["startedMs"] is None and empty["updatedMs"] is None

    def denied():
        raise ValueError("unavailable")

    with pytest.raises(ValueError):
        usage.begin("x", "a", BASE, "pick", denied)
    assert usage.summary(session) == empty
    attempt, _ = usage.begin("x", "a", BASE, "pick", lambda: True)
    pending = usage.summary(session)
    assert pending["startedMs"] == pending["updatedMs"] == wall[0]
    wall[0] += 150
    tick[0] = 2000
    assert usage.summary(session)["pending"] == 1
    attempt.observe(35)
    attempt.finish(False)
    done = usage.summary(session)
    assert done["updatedMs"] == wall[0] and done["startedMs"] == wall[0] - 150
    assert done["reportedTokens"] == 35 and done["pending"] == 0
    assert usage.summary(session | {"project": "b"})["startedMs"] is None
    tick[0] += 1801
    assert usage.summary(session)["startedMs"] is None
    assert BASE["secret"] not in json.dumps(done)


@pytest.mark.parametrize("failure", [False, True])
def test_final_statement_only_once_for_owner_even_on_failed_request(monkeypatch, failure):
    monkeypatch.setattr(assistant.usage, "_BOOKS", {})

    def provider(cfg, prompt):
        if prompt in dict(assistant.PROBES):
            cfg["_usage"](10)
            return dict(assistant.PROBES)[prompt]
        if failure:
            raise models.ModelError("failed")
        cfg["_usage"](11)
        return "eyes"

    monkeypatch.setattr(assistant, "_query", provider)
    cfg = BASE | {"requestLimit": 1, "budget": BUDGET}
    handle = call("checkModel", cfg, id="A")["handle"]
    opts = {"id": "A", "handle": handle, "prompt": "show eyes", "usage": True}
    if failure:
        with pytest.raises(ValueError, match="failed"):
            call("translate", **opts)
    else:
        call("translate", **opts)
    assert handle not in assistant._sessions
    assert call("modelSession", id="B", handle=handle, statement=True) == {"valid": False}
    assert call("modelSession", id="A", handle=handle) == {"valid": False}
    with pytest.raises(ValueError, match="授权已失效"):
        call("translate", **opts)
    report = call("modelSession", id="A", handle=handle, statement=True)
    assert not report["valid"] and report["statement"]["requests"] == 5
    assert report["statement"]["costs"] == {"CNY": 500}
    assert report["statement"]["reportedTokens"] == (40 if failure else 51)
    assert report["statement"]["unknown"] == int(failure)
    assert report["statement"]["failed"] == int(failure)
    assert BASE["secret"] not in str(report) and opts["prompt"] not in str(report)
    assert call("modelSession", id="A", handle=handle, statement=True) == {"valid": False}


@pytest.mark.parametrize("mode", ["expired", "forget", "daily"])
def test_closed_statement_cannot_renew_authorization_or_outlive_scope(monkeypatch, mode):
    monkeypatch.setattr(assistant.usage, "_BOOKS", {})

    def provider(cfg, prompt):
        return dict(assistant.PROBES).get(prompt, "eyes")

    monkeypatch.setattr(assistant, "_query", provider)
    cfg = BASE | {"requestLimit": 20 if mode == "daily" else 1, "budget": BUDGET}
    handle = call("checkModel", cfg, id="A")["handle"]
    call("translate", id="A", handle=handle, prompt="show eyes", usage=True)
    if mode == "forget":
        call("forget", id="A", handle=handle)
    elif mode == "expired":
        now = assistant.time.monotonic()
        monkeypatch.setattr(assistant.time, "monotonic", lambda: now + 91)
    result = call("modelSession", id="A", handle=handle, statement=True)
    if mode == "daily":
        assert result["statement"]["requests"] == 5 and not result["valid"]
        assert call("modelSession", id="A", handle=handle, statement=True) == {"valid": False}
    else:
        assert result == {"valid": False}
    assert handle not in assistant._sessions
    with pytest.raises(ValueError, match="授权已失效"):
        call("modelStats", id="A", handle=handle)


def test_other_studio_deleting_profile_invalidates_unclaimed_final_statement(tmp_path, monkeypatch):
    monkeypatch.setattr(assistant.usage, "_BOOKS", {})
    monkeypatch.setattr(assistant, "_statements", {})
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: dict(assistant.PROBES).get(p, "eyes"))
    row = call("saveModel", dict(BASE, requestLimit=1))["profiles"][0]
    handle = call("checkModel", row)["handle"]
    call("translate", handle=handle, prompt="preview", usage=True)
    assert handle not in assistant._sessions and len(assistant._statements) == 1
    profiles.manage(
        tmp_path, {"action": "removeModel", "config": row}, studio._write, lambda *_: None
    )
    assert call("modelSession", handle=handle, statement=True) == {"valid": False}
    assert not assistant._statements
