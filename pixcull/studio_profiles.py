"""Per-user model profiles. A profile never contains an API key or an authorization."""

import hashlib
import json
import re
import secrets
import sqlite3
import threading
from contextlib import closing, contextmanager

from pixcull.studio_models import PRESETS, PROTOCOLS, ModelError, settings

LOCK = threading.RLock()
_SERVICE = "PixCull Studio · personal models"
_FIELDS = ("endpoint", "preset", "protocol", "model")


@contextmanager
def _writer(root):
    # The in-process RLock cannot protect a second Studio server. Serialize the
    # entire read / version check / key rotation / replace sequence per user.
    # This separate SQLite lock file contains no profile or credential data.
    try:
        root.mkdir(parents=True, exist_ok=True)
        guard = root / "model-writes.sqlite3"
        if guard.is_symlink():
            raise OSError
        with closing(sqlite3.connect(guard, timeout=1.5)) as db:
            db.execute("BEGIN IMMEDIATE")
            yield
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise ModelError("另一个窗口正在保存配置，请稍后重试", code="profile_busy") from None
        raise ModelError("无法锁定配置，请检查本机目录权限") from None
    except (OSError, sqlite3.Error):
        raise ModelError("无法锁定配置，请检查本机目录权限") from None


def _vault():
    try:
        import keyring

        vault = keyring.get_keyring()
        if type(vault).__module__ in {
            "keyring.backends.macOS",
            "keyring.backends.Windows",
            "keyring.backends.SecretService",
        }:
            return vault
    except Exception:
        pass
    return None


def _key(root, record, operation, value=None):
    # Bind the OS entry to this user, immutable credential version and precise destination.
    account = hashlib.sha256(
        json.dumps(
            [str(root), record["uid"], record["version"], *[record[k] for k in _FIELDS]]
        ).encode()
    ).hexdigest()
    try:
        vault = _vault()
        if operation == "set":
            vault.set_password(_SERVICE, account, value)
            if vault.get_password(_SERVICE, account) != value:
                raise ValueError
        else:
            secret = vault.get_password(_SERVICE, account)
            if operation == "delete":
                if secret is not None:
                    vault.delete_password(_SERVICE, account)
                    if vault.get_password(_SERVICE, account) is not None:
                        raise ValueError
                return
            if operation == "peek" or secret:
                return secret
    except Exception:
        raise ModelError(
            "系统密钥库不可用或访问被拒绝，请解锁后重试", code="vault_locked"
        ) from None
    if operation == "get":
        raise ModelError("当前账户的系统密钥库中没有这份密钥", code="vault_missing")


# A credential is named by user directory, profile, version and destination.
# The atomic replacement of models.json is the commit point. Keep both
# versions until that point. The journal needs no passwords or labels.
_PENDING = "model-key-pending.json"


def _ref(row):
    if row:
        return {k: row[k] for k in ("uid", "version", "stored", *_FIELDS)}


def _pending(root):
    path = root / _PENDING
    try:
        if path.is_symlink() or (path.exists() and path.stat().st_size > 8192):
            raise ValueError
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise ModelError("无法读取密钥清理记录，请检查本机配置目录") from None


def _ticket(pending):
    return hashlib.sha256(pending).hexdigest() if pending is not None else None


def _finish(root, pending):
    """Clean only the unreferenced version. Caller holds the cross-process writer."""
    try:
        old, new = json.loads(pending)
        uid = (old or new)["uid"]
        for row in (old, new):
            if row is not None and (
                _ref(row) != row
                or row["uid"] != uid
                or not all(re.fullmatch("[0-9a-f]{32}", row[k]) for k in ("uid", "version"))
                or type(row["stored"]) is not bool
                or any(not isinstance(row[k], str) for k in _FIELDS)
            ):
                raise ValueError
        if old and new and old["version"] == new["version"]:
            raise ValueError
    except (TypeError, AttributeError, KeyError, ValueError, RecursionError):
        raise ModelError("密钥清理记录不完整，未移除任何密钥") from None
    current = _ref(_read(root).get(uid))
    if current not in (new, old):
        raise ModelError("配置与清理记录不一致，未移除任何密钥", code="profile_changed")
    unused = old if current == new else new
    if unused and unused["stored"]:
        _key(root, unused, "delete")
    try:
        (root / _PENDING).unlink()
    except OSError:
        raise ModelError("请检查本机配置目录的写入权限，再完成清理") from None


def _read(root):
    file = root / "models.json"
    if not file.exists():
        return {}
    try:
        records = {}
        for row in json.loads(file.read_bytes()):
            uid = row["uid"]
            if not all(re.fullmatch("[a-f0-9]{32}", value) for value in (uid, row["version"])):
                raise ValueError
            records[uid] = {
                **settings(row),
                "uid": uid,
                "version": row["version"],
                "label": _label(row["label"]),
                "stored": row["stored"] is True,
            }
        return records
    except Exception:
        raise ModelError("模型配置文件无法读取，请检查本机 models.json") from None


def _label(label):
    label = label.strip()
    if not label or not label.isprintable() or len(label) > 64 or "sk-" in label:
        raise ModelError("请填写 1 至 64 字的配置名称，不含密钥")
    return label


def _current(records, data):
    row = records.get(data.get("uid"))
    if row is None or data.get("version") != row["version"]:
        raise ModelError("配置已更改或已删除，请重新载入", code="profile_changed")
    return row


def resolve(root, data, listing=False):
    cfg = settings(data, listing)
    cfg["secret"] = data.get("secret", "").strip()
    if data.get("uid"):
        with LOCK:
            row = _current(_read(root), data)
            if any(cfg[k] != row[k] for k in _FIELDS):
                raise ModelError("模型或地址已修改，请先另存或更新配置")
            if cfg["role"] != row["role"] or cfg["requestLimit"] != row["requestLimit"]:
                raise ModelError("分工或请求上限已改变，请先更新配置")
            if cfg["budget"] != row["budget"]:
                raise ModelError("估算预算已改变，请先更新配置")
            if not cfg["secret"] and row["stored"]:
                cfg["secret"] = _key(root, row, "get")
                check_version(root, row)
            cfg.update(uid=row["uid"], version=row["version"])
    return cfg


def check_version(root, cfg):
    if cfg.get("uid"):
        _current(_read(root), cfg)


def manage(root, req, write, revoke):
    action = req["action"]
    if action == "modelProfiles":
        with LOCK:
            return {
                "profiles": list(_read(root).values()),
                "vault": _vault() is not None,
                "keyCleanup": _ticket(_pending(root)),
                "presets": PRESETS,
                "protocols": PROTOCOLS,
            }
    if action == "verifyModelKey":
        with LOCK:
            row = _current(_read(root), req["config"])
            if not row["stored"]:
                raise ModelError("此配置未保存密钥", code="vault_missing")
            _key(root, row, "get")
            check_version(root, row)
            return {"accessible": True}
    with LOCK, _writer(root):
        pending = _pending(root)
        if action == "cleanupModelKey":
            if pending is None or req.get("ticket") != _ticket(pending):
                raise ModelError("清理状态已变化，请重新打开个人模型", code="cleanup_changed")
            _finish(root, pending)
            return {"keyCleanup": None}
        if pending is not None:
            raise ModelError("请先完成上次密钥清理，再保存配置", code="cleanup_pending")
        records = _read(root)
        data = req["config"]
        old = _current(records, data) if data.get("uid") else None
        if action in ("removeModel", "removeKey") and not old:
            raise ModelError("请先选择已保存的配置")
        uid = old["uid"] if old else secrets.token_hex(16)
        previous = _key(root, old, "peek") if old and old["stored"] else None
        if action == "removeModel":
            del records[uid]
        elif action == "removeKey":
            records[uid] = {**old, "stored": False, "version": secrets.token_hex(16)}
        else:
            cfg = settings(data)
            if not old and len(records) >= 32:
                raise ModelError("最多保存 32 个配置，请先删除闲置配置")
            label = _label(data.get("label") or cfg["model"][:64])
            stored = data.get("stored") is True
            secret = data.get("secret", "").strip()
            if old and old["stored"] and not stored:
                raise ModelError("请先明确移除已存密钥")
            if stored and not secret:
                if not old or not old["stored"] or any(old[k] != cfg[k] for k in _FIELDS):
                    raise ModelError("请为此配置重新输入 API Key")
                if not previous:
                    raise ModelError("此账户没有对应密钥", code="vault_missing")
                secret = previous
            public = (label, cfg["model"], cfg["endpoint"])
            if (secret and not re.fullmatch(r"[!-~]{1,4096}", secret)) or any(
                value and value in field for value in (secret, previous) for field in public
            ):
                raise ModelError("密钥无效，或疑似被填入了公开字段")
            records[uid] = {
                **cfg,
                "label": label,
                "uid": uid,
                "stored": stored,
                "version": secrets.token_hex(16),
            }
        new = records.get(uid)
        if any(row and row["stored"] for row in (old, new)):
            if _vault() is None:
                raise ModelError("系统密钥库不可用，请解锁后重试", code="vault_locked")
            pending = json.dumps([_ref(old), _ref(new)]).encode()
            try:
                write(root / _PENDING, pending)
            except OSError:
                raise ModelError("无法暂存密钥清理记录，请检查目录权限") from None
        try:
            if new and new["stored"]:
                _key(root, new, "set", secret)
            write(
                root / "models.json",
                json.dumps(list(records.values()), ensure_ascii=False).encode(),
            )
        except Exception as exc:
            if pending is not None:
                try:
                    _finish(root, pending)
                except ModelError:
                    raise ModelError(
                        "配置未保存，仍需清理本次密钥", code="cleanup_pending"
                    ) from None
            if isinstance(exc, ModelError):
                raise
            raise ModelError("无法保存配置，请检查目录权限") from None
        if old:
            revoke(root, uid)
        if pending is not None:
            try:
                _finish(root, pending)
                pending = None
            except ModelError:
                # The new profile is already authoritative. Do not undo a completed
                # removal or report success for the outstanding credential deletion.
                pass
        return {"profiles": list(records.values()), "uid": uid, "keyCleanup": _ticket(pending)}
