"""Same-origin, loopback-only studio routes on the PixCull review server."""

from __future__ import annotations

import csv
import json
import sqlite3
from urllib.parse import urlparse


def local(handler):
    host = handler.headers.get("Host", "")
    try:
        addr = urlparse("//" + host)
        return (
            handler._is_loopback_client()
            and addr.hostname in ("localhost", "127.0.0.1", "::1")
            and addr.username is None
            and not addr.path
            and (addr.port or 80) == handler.server.server_port
        )
    except ValueError:
        return False


def dispatch(handler, path):
    # Scrolling can retire a thumbnail while its response is still in flight.
    try:
        return _dispatch(handler, path)
    except ConnectionError:
        handler.close_connection = True


def _dispatch(handler, path):
    from pixcull import studio
    from pixcull.studio_models import ModelError

    if not local(handler):
        return handler.send_error(403)
    handler._extra_headers = [
        ("Cross-Origin-Resource-Policy", "same-origin"),
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
    ]
    try:
        fields = path.split("/")
        if (
            handler.command == "GET"
            and len(fields) == 5
            and fields[2] in ("thumb", "large", "full", "original", "inspection", "proof")
        ):
            body = studio.image(
                fields[3], int(fields[4]), fields[2] if fields[2] != "thumb" else False
            )
            handler.send_response(200)
            for key, value in handler._extra_headers:
                handler.send_header(key, value)
            handler.send_header("Content-Type", "image/jpeg")
            handler.send_header("Content-Length", str(len(body)))
            handler.send_header("Cache-Control", "private, no-store")
            handler.end_headers()
            return handler.wfile.write(body)
        if (
            handler.command != "POST"
            or handler.headers.get("Origin") != "http://" + handler.headers.get("Host", "")
            or handler.headers.get("X-PixCull-Studio") != "1"
        ):
            return handler.send_error(403)
        size = int(handler.headers.get("Content-Length", "0"))
        file = len(fields) == 5 and fields[2] == "upload"
        if not 0 < size <= (studio.MAX_FILE if file else 8 * 1024**2):
            raise ValueError("请求大小超出范围")
        data = handler.rfile.read(size)
        if path in ("/studio/preview", "/studio/proof"):
            from pixcull.studio_proof import thumbnail

            req = json.loads(data)
            proof = path.endswith("proof")
            motion = []
            payload = thumbnail(req) if proof else studio.render_preview(req, motion=motion)
            paired = not proof and "syncStamp" in req
            handler.send_response(200)
            handler.send_header("Content-Type", "application/octet-stream" if paired else "image/jpeg")
            handler.send_header("Content-Length", str(len(payload)))
            if motion:
                handler.send_header("X-PixCull-Brush", json.dumps(motion, allow_nan=False))
            handler.send_header("Cache-Control", "private, no-store")
            handler.end_headers()
            return handler.wfile.write(payload)
        if file:
            studio.upload(fields[3], int(fields[4]), data)
            result = {}
        elif path == "/studio/api":
            result = studio.command(json.loads(data))
        else:
            return handler.send_error(404)
        return handler._send_json(200, studio._json(result))
    except ConnectionError:
        raise
    except studio.AnalysisSourceError as exc:
        return handler._send_json(
            409, studio._json({"error": str(exc), "code": "analysis_source", "index": exc.index})
        )
    except studio.CardProjectConflictError as exc:
        return handler._send_json(409, studio._json({"error": str(exc), "code": "card_project"}))
    except ModelError as exc:
        status = 409 if exc.code in ("profile_changed", "profile_busy") else 400
        return handler._send_json(status, studio._json(exc.public()))
    except PermissionError:
        message = "没有读取权限，请检查文件夹授权"
    except (KeyError, IndexError, TypeError, AttributeError):
        message = "项目数据不完整，请刷新后重试"
    except (ValueError, OSError, csv.Error, sqlite3.Error) as e:
        message = str(e)
    return handler._send_json(400, studio._json({"error": message}))
