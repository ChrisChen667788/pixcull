"""Opt-in offline reviewer pairing. A grant belongs to one project and role.

Only a public browser key is enrolled. Each bundle uses fresh keys for its
preview and return channel. Revoking a grant is independent of project undo.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets

from cryptography.exceptions import InvalidTag, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_PACK = "pixcull.device-pack.v1"
_REPLY = "pixcull.device-reply.v1"
_INVALID = "请使用这台浏览器下载的配对文件"
_BLOCKED = "接收端未登记、角色不符或已停用，未授权此次交接"


def _encode(data):
    return base64.b64encode(data).decode("ascii")


def _decode(value, limit):
    if not isinstance(value, str) or not 0 < len(value) <= limit:
        raise ValueError
    return base64.b64decode(value, validate=True)


def _key(value):
    try:
        der = _decode(value, 1024)
        key = serialization.load_der_public_key(der)
        if (
            not isinstance(key, rsa.RSAPublicKey)
            or key.key_size != 3072
            or key.public_numbers().e != 65537
            or key.public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
            )
            != der
        ):
            raise ValueError
        return key, hashlib.sha256(der).hexdigest()
    except (ValueError, UnsupportedAlgorithm, TypeError):
        raise ValueError(_INVALID) from None


def _registry(p):
    path = p / "review-devices.json"
    if path.is_symlink():
        raise ValueError("接收端记录不可用")
    return path, json.loads(path.read_bytes()) if path.exists() else {}


def _public(key, data):
    return {"id": key, "role": data["role"], "name": data["name"], "active": data["active"]}


def available(p):
    return [_public(k, v) for k, v in _registry(p)[1].items()]


def media_scope(fields):
    from pixcull.studio_proof import token

    if (
        not isinstance(fields, list)
        or len(fields) != 3
        or any(
            not isinstance(x, str) or not x.strip() or len(x) > 100 or not x.isprintable()
            for x in fields
        )
    ):
        raise ValueError("媒体席请填写场次、组别和收件代号")
    return token("media-scope-v1", [x.strip() for x in fields])


def media_devices(p):
    groups = {}
    for key, row in _registry(p)[1].items():
        if row["active"] and row["role"] == "media":
            groups.setdefault(row["scope"], []).append(_public(key, row))
    return groups


def require(p, device, role):
    row = _registry(p)[1].get(device) if isinstance(device, str) else None
    if not row or not row["active"] or row["role"] != role:
        raise ValueError(_BLOCKED)
    key, fingerprint = _key(row["publicKey"])
    if fingerprint != device:
        raise ValueError(_BLOCKED)
    return key


def update(p, req, roles, write):
    path, records = _registry(p)
    device = req.get("device")
    if req.get("confirm") is not True or not isinstance(device, str):
        raise ValueError("请先核对接收端并明确确认")
    if req["action"] == "deviceRevoke":
        if device not in records or not records[device]["active"]:
            raise ValueError(_BLOCKED)
        row = records[device]
        row.pop("publicKey", None)
        row["active"] = False
    else:
        data = req.get("pairing")
        if (
            not isinstance(data, dict)
            or set(data) != {"schema", "publicKey"}
            or data["schema"] != "pixcull.pair.v1"
        ):
            raise ValueError(_INVALID)
        _, fingerprint = _key(data["publicKey"])
        if device != fingerprint:
            raise ValueError("接收端指纹不一致，未登记")
        role, name = req.get("role"), req.get("name")
        if (
            not isinstance(role, str)
            or role not in roles
            or not isinstance(name, str)
            or not name.isprintable()
            or not 1 <= len(name.strip()) <= 32
        ):
            raise ValueError("请选择角色并填写 1 至 32 字的本机备注名")
        if device in records:
            raise ValueError("接收端已登记或已停用，请勿重复使用")
        if len(records) >= 256:
            raise ValueError("本项目接收端记录已满")
        row = records[device] = {
            "name": name.strip(),
            "role": role,
            "publicKey": data["publicKey"],
            "active": True,
        }
        if role == "media":
            row["scope"] = media_scope(req.get("scope"))
    write(path, json.dumps(records, ensure_ascii=False).encode())
    return _public(device, row)


def seal(p, device, record, pack):
    key = require(p, device, pack["role"])
    content = AESGCM.generate_key(bit_length=256)
    reply = _encode(AESGCM.generate_key(bit_length=256))
    wrapped = key.encrypt(
        content,
        padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )
    nonce = secrets.token_bytes(12)
    payload = json.dumps({**pack, "reply": reply}, ensure_ascii=False).encode()
    if len(payload) > 45 * 1024**2:
        raise ValueError("此批预览较大，请减少选中照片后再试")
    encrypted = AESGCM(content).encrypt(nonce, payload, pack["batch"].encode("ascii"))
    record.update(device=device, replyKey=reply)
    return {
        "schema": _PACK,
        "batch": pack["batch"],
        "device": device,
        "key": _encode(wrapped),
        "nonce": _encode(nonce),
        "payload": _encode(encrypted),
    }


def unseal(p, record, feedback):
    batch = feedback["batch"]
    require(p, record["device"], record["role"])
    try:
        if set(feedback) != {"schema", "batch", "nonce", "payload"} or feedback["schema"] != _REPLY:
            raise ValueError
        nonce = _decode(feedback["nonce"], 16)
        if len(nonce) != 12:
            raise ValueError
        payload = AESGCM(_decode(record["replyKey"], 44)).decrypt(
            nonce, _decode(feedback["payload"], 350000), batch.encode("ascii")
        )
        data = json.loads(payload)
        if not isinstance(data, dict) or data.get("batch") != batch:
            raise ValueError
        return data
    except (ValueError, InvalidTag, RecursionError, KeyError):
        raise ValueError("加密意见未通过核对，请重新选择原接收端导出的文件") from None
