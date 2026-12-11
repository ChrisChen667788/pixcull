"""v2.43.2 — the publish audit, as a test instead of a habit.

CLAUDE.md has listed what must not go public since the 2026-06-05 leak
(a key fixture, the owner's personal email and the literal `/Users/<name>`
home path all reached GitHub).  The audit that enforces it has been a
manual grep over ``git diff origin/main..main`` run before each push.

**A diff-scoped audit only ever sees new lines.**  Anything committed
before the habit started is invisible to it forever, and that is exactly
what happened: real wedding clients' names, the owner's external drive
name and their photo folder layout sat in eight public files across
dozens of releases, and every pre-push audit passed, because none of it
was ever in a diff again.

So this scans the whole tree.  It is a test, not a checklist, which means
it runs on every gate and in CI rather than when someone remembers.

Patterns are assembled at runtime from fragments.  That is not paranoia
about this file being read — it is so that this file cannot itself be
what a secret scanner or a future grep matches on.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# v3.70 — inverted. This was an allowlist of sixteen text extensions,
# and it silently excluded fifty-eight tracked text files: `.env.example`,
# the Lightroom plugin's six `.lua`, ten `.swift`, twenty-two `.svg`, the
# Homebrew cask, `.gitignore`. Nothing was leaking in them — every gate
# below was run against exactly those files and all seven passed — but a
# privacy sweep that reports "the repository is clean" while never
# opening a file type is making a claim it did not check.
#
# An allowlist of text types has to be extended every time somebody adds
# a language. A denylist of binary types only has to be extended when
# somebody adds a binary format, and getting that wrong is loud (a
# decode error) rather than silent. Anything that fails to decode as
# UTF-8 is skipped as binary regardless.
_BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".bmp", ".tiff",
    ".heic", ".dng", ".cr2", ".cr3", ".arw", ".nef", ".raf",
    ".mp3", ".wav", ".m4a", ".aac", ".flac",
    ".mp4", ".mov", ".avi", ".mkv", ".webm",
    ".pdf", ".zip", ".gz", ".tar", ".bz2", ".xz", ".7z",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".joblib", ".npz", ".npy", ".onnx", ".pt", ".pth", ".safetensors",
    ".so", ".dylib", ".dll", ".pyc", ".pyd", ".o", ".a",
    ".cube", ".icc", ".psd", ".sketch", ".xcf",
}
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__",
              "dist", "dist_wheel", "build", ".pytest_cache"}


def _tracked_files() -> list[Path]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    files = []
    for name in out.stdout.split("\0"):
        if not name:
            continue
        p = ROOT / name
        if any(part in _SKIP_DIRS for part in p.parts):
            continue
        if p.suffix.lower() in _BINARY_SUFFIXES or not p.is_file():
            continue
        files.append(p)
    return files


def test_the_sweep_is_actually_reading_the_repository(tracked_text):
    """v3.70 — every gate in this file is of the form "no file contains
    X", and every one of them passes when the file list is empty. The
    discovery is a `git ls-files` and a suffix filter; break either and
    the whole privacy sweep goes green having opened nothing, in exactly
    the shape of a sweep that found nothing wrong.

    The number is a floor, not a target — it only has to be too large to
    reach by accident."""
    assert len(tracked_text) >= 600, (
        f"the hygiene sweep read {len(tracked_text)} files. It should see "
        "the whole tracked tree; at this size it is not checking what it "
        "reports on.")
    # And it has to be reading real content, not empty strings.
    total = sum(len(text) for _, text in tracked_text)
    assert total > 1_000_000, (
        f"{len(tracked_text)} files but only {total} characters — the "
        "reader is returning empty content")


@pytest.fixture(scope="module")
def tracked_text() -> list[tuple[Path, str]]:
    out = []
    for p in _tracked_files():
        try:
            out.append((p, p.read_text(encoding="utf-8")))
        except (UnicodeDecodeError, OSError):
            continue          # binary or unreadable: not our business
    assert out, "scanned nothing — the file walk is broken"
    return out


def _mask(s: str) -> str:
    """What a failure message may show of a match: its start and length."""
    keep = 4 if len(s) >= 12 else 1
    return f"{s[:keep]}…(len {len(s)})"


def _hits(corpus, pattern: re.Pattern, *, allow=()) -> list[str]:
    """`path:line: <the line, with every match masked>`.

    2026-12 — the match itself used to be printed with its line. These
    gates fail on CI too, and the Actions log of a public repository is
    public: a key, a client's name or a personal address that a gate
    caught would be published again by the gate's own failure message.
    The location is what a fix needs; the value is not.
    """
    found = []
    for path, body in corpus:
        rel = path.relative_to(ROOT).as_posix()
        if rel in allow or rel == "tests/test_repo_hygiene.py":
            continue
        for i, line in enumerate(body.splitlines(), 1):
            if pattern.search(line):
                shown = pattern.sub(lambda m: _mask(m.group(0)), line)
                found.append(f"{rel}:{i}: {shown.strip()[:110]}")
    return found


# ── real people ───────────────────────────────────────────────────────

def test_no_real_client_names(tracked_text):
    """Two wedding clients, named in eight public files until v2.43.2.

    They are the strongest case here: the photographer's clients never
    agreed to appear in a public repository. Use the pseudonymous shoot
    code `wedding-A` instead.
    """
    names = ("李慧", "李翔")     # assembled, not written
    pat = re.compile("|".join(names))
    hits = _hits(tracked_text, pat)
    assert not hits, "real client names in tracked files:\n" + "\n".join(hits)


# ── the owner's machine ───────────────────────────────────────────────

def test_no_private_drive_names(tracked_text):
    """Ban the owner's *own* drives, not the string ``/Volumes/``.

    Generic illustrative volumes are fine and useful — ``/Volumes/SSD``
    in a placeholder, ``/Volumes/EOS_DIGITAL`` (Canon's own card label),
    ``/Volumes/Backup`` in a checklist.  None of those say anything about
    a particular person's hardware.

    A named personal drive does: it exposes what the owner plugs in and,
    through the paths beside it, how their client folders are laid out.
    Extend this list when a new one shows up in a doc — that is a smaller
    ask than the false positives a blanket rule produced.
    """
    private = ["One" + " Touch", "HP" + " ZHAN"]
    pat = re.compile("|".join(re.escape(p) for p in private))
    hits = _hits(tracked_text, pat)
    assert not hits, ("private drive names (write /Volumes/<drive>/):\n"
                      + "\n".join(hits))


def test_no_literal_home_paths(tracked_text):
    """Ban *this machine's* username, never a hardcoded one.

    Part of the 2026-06-05 leak was the literal `/Users/<name>` home
    path.  A blanket ``/Users/…`` ban flags things that must stay: the
    locale files ship `/Users/you`-style UI placeholders in a dozen
    languages, and the redaction feature's own tests need `/Users/alice`
    to have anything to redact.

    So the pattern is derived from ``Path.home()`` at runtime.  That
    catches the real regression — the maintainer pasting their own path
    into a doc — without this file ever writing the username down, which
    would be the very leak it guards.  On CI the home dir is a build
    account and the test passes trivially; the machine that can leak the
    name is the machine that checks for it.
    """
    me = Path.home().name
    if not me or len(me) < 3 or me in ("root", "home", "user", "runner"):
        pytest.skip(f"home dir {me!r} is not a personal username")
    pat = re.compile(r"/(?:Users|home)/" + re.escape(me) + r"\b")
    hits = _hits(tracked_text, pat)
    assert not hits, ("this machine's home path appears in tracked files "
                      "(use ~ / $HOME / Path('~/…').expanduser()):\n"
                      + "\n".join(hits))


# ── secrets ───────────────────────────────────────────────────────────

_KEY_PREFIXES = ["sk" + "-", "pypi" + "-Ag", "ghp" + "_", "gho" + "_",
                 "hf" + "_", "AKIA", "xox" + "b-",
                 # v2.48 — MiniMax. Now that M3 is the primary judge this
                 # repo handles a MiniMax key on every run, and the old
                 # list matched none of its shapes: the JWT form their
                 # console has historically issued (eyJ…), and the sk-
                 # style form (already covered above, but the `sk-cp-`
                 # variant is worth naming so the intent survives).
                 "eyJhbGciOi", "sk" + "-cp-"]
_KEY_PREFIX_PAT = re.compile("(" + "|".join(re.escape(p) for p in _KEY_PREFIXES)
                             + r")[A-Za-z0-9_\-]{16,}")


def test_no_key_or_token_literals(tracked_text):
    """Never a key literal, including in fixtures — build them at runtime.

    The shape is what a secret scanner matches; whether the value is real
    is not something the scanner (or a future reader) can tell.
    """
    hits = _hits(tracked_text, _KEY_PREFIX_PAT)
    assert not hits, "key/token literals:\n" + "\n".join(hits)


# ── secrets the prefix list cannot see ────────────────────────────────
#
# 2026-12. The owner's other public repository had four real API keys
# committed to it in April and force-pushed away the same day. The
# overwritten commits could still be fetched from GitHub by hash eight
# months later, and a fifth token sat in a commit message. A full audit
# of this repository on 2026-12-08 found it clean, and found what the
# gates above could not have seen: a ModelScope token (named in CLAUDE.md
# as one of the three keys this project handles) matches none of the
# prefixes; a key in a commit message or in a line that was added and
# then deleted before a push is not in the tree at all; and a real key
# with no vendor prefix is caught by nothing that looks at shapes.

# Built from fragments for the same reason as everything else here.
_SHAPES: list[tuple[str, re.Pattern]] = [
    ("ModelScope token", re.compile(
        r"(?<![A-Za-z0-9_-])" + "ms" + r"-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}"
        r"-[0-9a-f]{4}-[0-9a-f]{12}")),   # not `kms-<uuid>`: hence the look-behind
    ("GitHub fine-grained token", re.compile("github" + "_pat_" + r"[A-Za-z0-9_]{40,}")),
    ("Google API key", re.compile(r"(?<![A-Za-z0-9_-])" + "AI" + "za" + r"[0-9A-Za-z_-]{35}")),
    ("private key block", re.compile(
        "-----BEGIN " + r"(?:RSA |EC |OPENSSH |DSA |PGP )?" + "PRIVATE" + " KEY")),
    ("Tripo key", re.compile(r"(?<![A-Za-z0-9_])(?:t" + "sk|tcli)_" + r"[A-Za-z0-9_-]{24,}")),
    ("Slack token", re.compile(r"(?<![A-Za-z0-9])" + "xo" + r"x[aprs]-[A-Za-z0-9-]{16,}")),
    ("npm token", re.compile(r"(?<![A-Za-z0-9_])" + "np" + r"m_[A-Za-z0-9]{36}")),
]

_PLACEHOLDER = re.compile(
    r"x{4,}|X{4,}|your[_-]|example|placeholder|change[_-]?me|dummy|redacted"
    r"|<[^>]*>|\.{3}|\*{3,}|\$\{|\$\(|not[-_ ]?(?:set|real|required)", re.I)


def _sequential_run(s: str, n: int = 5) -> bool:
    """`12345`, `abcde`: typed by hand. A random key does not do that."""
    t, run = s.lower(), 1
    for a, b in zip(t, t[1:]):
        run = run + 1 if a.isalnum() and b.isalnum() and ord(b) == ord(a) + 1 else 1
        if run >= n:
            return True
    return False


def _is_placeholder(value: str) -> bool:
    v = value.strip().strip("\"'")
    return (not v or bool(_PLACEHOLDER.search(v)) or v.startswith(("/", "~/", "./"))
            or bool(re.fullmatch(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+", v))   # a variable name
            or len(set(v)) < 6 or _sequential_run(v))


def _secret_shapes(text: str) -> list[tuple[int, str, str]]:
    """(line, what it looks like, masked) for every shape in ``text``."""
    out = []
    pats = [("key literal", _KEY_PREFIX_PAT)] + _SHAPES
    for name, pat in pats:
        for m in pat.finditer(text):
            out.append((text.count("\n", 0, m.start()) + 1, name, _mask(m.group(0))))
    bearer = re.compile("[Bb]" + r"earer[ \t]+([A-Za-z0-9_\-.]{32,})")
    for m in bearer.finditer(text):
        if not _is_placeholder(m.group(1)):
            out.append((text.count("\n", 0, m.start()) + 1, "bearer token", _mask(m.group(1))))
    return out


def test_the_shapes_catch_what_they_name():
    """Each shape, on a value built here at runtime, and the two things
    they must not match: a `kms-<uuid>` receipt id and a placeholder."""
    import random
    rnd = random.Random(7)
    hexs = lambda n: "".join(rnd.choice("0123456789abcdef") for _ in range(n))
    alnum = lambda n: "".join(rnd.choice("ABCDEFGHJKMNPQRSTVWXYZabcdefghjkmnpqrstvwxyz23456789") for _ in range(n))
    uuid = "-".join(hexs(k) for k in (8, 4, 4, 4, 12))
    samples = {
        "ModelScope token": "ms" + "-" + uuid,
        "GitHub fine-grained token": "github" + "_pat_" + alnum(60),
        "Google API key": "AI" + "za" + alnum(35),
        "private key block": "-----BEGIN " + "PRIVATE" + " KEY-----",
        "Tripo key": "t" + "sk_" + alnum(40),
        "Slack token": "xo" + "xp-" + alnum(30),
        "npm token": "np" + "m_" + alnum(36),
        "key literal": "s" + "k-" + alnum(40),
        "bearer token": "Bear" + "er " + alnum(40),
    }
    for name, sample in samples.items():
        found = [n for _, n, _ in _secret_shapes(f"x = '{sample}'")]
        assert name in found, f"{name} not matched"
        assert all(sample not in s for _, _, s in _secret_shapes(sample)), "unmasked"
    assert _secret_shapes("receipt k" + "ms" + "-" + uuid) == []
    assert _secret_shapes("Authorization: " + "Bear" + "er <your-token-here-please-replace-it>") == []


def test_no_structured_secret_literals(tracked_text):
    """The shapes `_KEY_PREFIXES` cannot express."""
    hits = []
    for path, body in tracked_text:
        rel = path.relative_to(ROOT).as_posix()
        if rel == "tests/test_repo_hygiene.py":
            continue
        hits += [f"{rel}:{ln}: {name} {shown}" for ln, name, shown in _secret_shapes(body)]
    assert not hits, "secret-shaped literals:\n" + "\n".join(hits)


_DOC_LIKE = re.compile(
    r"\.(md|txt|rst|ya?ml|toml|ini|cfg|conf|sh|bash|zsh|env|example|plist)$"
    r"|(^|/)(Dockerfile[^/]*|Makefile|\.env[^/]*)$", re.I)
_KEY_ASSIGNMENT = re.compile(
    r"^[ \t>*+-]*(?:export[ \t]+)?([A-Z][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*)"
    r"[ \t]*[=:][ \t]*[\"']?([A-Za-z0-9_\-./+=]{16,})", re.M)
#: names that end like a secret but hold a pointer to one, or a public id
_NOT_A_SECRET_NAME = re.compile(r"_(?:ID|PATH|FILE|DIR|URL|URI|ENV|HOST|PROFILE|ACCOUNT)$")


def _key_assignments(rel: str, body: str) -> list[str]:
    if not _DOC_LIKE.search(rel):
        return []
    out = []
    for m in _KEY_ASSIGNMENT.finditer(body):
        name, value = m.group(1), m.group(2)
        if _NOT_A_SECRET_NAME.search(name) or _is_placeholder(value) or value.startswith("http"):
            continue
        out.append(f"{rel}:{body.count(chr(10), 0, m.start()) + 1}: {name}={_mask(value)}")
    return out


def test_docs_carry_no_key_assignment(tracked_text):
    """`SOME_API_KEY=<a real value>` in a doc or config file.

    That is the form the April leak took in the other repository — a
    product doc listing the `.env` it was written from. It has no vendor
    prefix to match, so only the name gives it away. Placeholders
    (`your-…`, `xxxx`, `<…>`, paths, `12345`) pass."""
    hits = []
    for path, body in tracked_text:
        hits += _key_assignments(path.relative_to(ROOT).as_posix(), body)
    assert not hits, ("a key-like value assigned in a doc or config file "
                      "(write a placeholder):\n" + "\n".join(hits))


def test_key_assignment_rule_sees_a_real_shape_and_not_a_placeholder():
    import random
    rnd = random.Random(11)
    value = "".join(rnd.choice("ABCDEFGHJKMNPQRSTVWXYZabcdefghjkmnpqrstvwxyz23456789") for _ in range(40))
    assert len(_key_assignments("PRD.md", f"## setup\nVEO_API_KEY={value}\n")) == 1
    assert value not in "".join(_key_assignments("PRD.md", f"VEO_API_KEY={value}"))
    for ok in ("your-key-goes-here-x", "xxxx-xxxx-xxxx-xxxx", "/secure/path/to/key.p8",
               "F1234567890ABCDEF", "SOME_OTHER_VARIABLE_NAME"):
        assert _key_assignments("docs/a.md", f"APP_PASSWORD={ok}") == [], ok
    assert _key_assignments("docs/a.md", f"GPG_RELEASE_KEY_ID={value}") == []
    assert _key_assignments("pixcull/a.py", f"OPENAI_API_KEY={value}") == []   # code: right side is an expression
    # an empty value on one line must not take the next line as its value
    assert _key_assignments(".env.example", "MINIMAX_API_KEY=\nAPPLE_NOTARY_PROFILE_NAME_LONG=1\n") == []


# The secrets this machine actually holds. Compared verbatim, in memory,
# never printed: a key with no recognisable shape is still caught, and a
# new vendor's format needs no new pattern.
_KEY_ENV_NAMES = ("DEEPSEEK_API_KEY", "MINIMAX_API_KEY", "MODELSCOPE_API_TOKEN",
                  "UNSPLASH_ACCESS_KEY", "OPENAI_API_KEY", "PIXCULL_API_KEY",
                  "PIXCULL_VLM_API_KEY", "PIXCULL_STRIPE_WEBHOOK_SECRET",
                  "PIXCULL_WECHAT_APIV3_KEY")


def _this_machines_real_keys(home: Path | None = None, root: Path | None = None,
                             environ=None, platform: str | None = None) -> list[tuple[str, str]]:
    """(where it came from, value). Sources: the app's own config.json
    (where the launcher stores the DeepSeek / Unsplash keys — see
    `_app_data_dir` in serve_app.py), any `.env*` beside the checkout,
    `~/.minimax_key_tmp` (CLAUDE.md), and the key variables the code
    reads, if set in this shell."""
    import json
    import os
    import sys as _sys
    home = home or Path.home()
    root = root or ROOT
    environ = os.environ if environ is None else environ
    platform = platform or _sys.platform
    found: dict[str, str] = {}

    def keep(label, name, value):
        if (isinstance(value, str) and len(value.strip()) >= 16
                and re.search(r"key|token|secret|password", name, re.I)
                and not _is_placeholder(value)):
            found.setdefault(value.strip(), label)

    app = (home / "Library" / "Application Support" / "PixCull"
           if platform == "darwin" else home / ".pixcull")
    cfg = app / "config.json"
    if cfg.is_file():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            data = {}
        stack = [("", data)]
        while stack:
            prefix, node = stack.pop()
            if isinstance(node, dict):
                for k, v in node.items():
                    if isinstance(v, (dict, list)):
                        stack.append((prefix + k + ".", v))
                    else:
                        keep(f"app config.json:{prefix}{k}", k, v)
    for env_file in sorted(root.glob(".env*")):
        if "example" in env_file.name or not env_file.is_file():
            continue
        for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
            if m and not line.lstrip().startswith("#"):
                keep(f"{env_file.name}:{m.group(1)}", m.group(1), m.group(2).strip().strip("\"'"))
    tmp = home / ".minimax_key_tmp"
    if tmp.is_file():
        keep("~/.minimax_key_tmp", "key", tmp.read_text(encoding="utf-8", errors="ignore"))
    for name in _KEY_ENV_NAMES:
        keep(f"${name}", name, environ.get(name, ""))
    return [(label, value) for value, label in found.items()]


def test_the_real_key_collector_reads_every_source(tmp_path):
    """If the collector breaks, the test below does not fail — it skips,
    and a skip reads as "nothing to compare". So the collector is checked
    on its own, against a home and a checkout built here."""
    import json
    import random
    rnd = random.Random(3)
    key = lambda: "".join(rnd.choice("ABCDEFGHJKMNPQRSTVWXYZabcdefghjkmnpqrstvwxyz23456789") for _ in range(36))
    k_cfg, k_nested, k_env, k_tmp, k_var = key(), key(), key(), key(), key()
    home, root = tmp_path / "home", tmp_path / "repo"
    app = home / "Library" / "Application Support" / "PixCull"
    app.mkdir(parents=True)
    root.mkdir()
    (app / "config.json").write_text(json.dumps(
        {"deepseek_api_key": k_cfg, "cloud": {"upload_token": k_nested},
         "theme": "dark", "some_key": "short"}))
    (root / ".env.local").write_text(f"# OTHER_KEY={key()}\nMINIMAX_API_KEY={k_env}\nPORT=3100\n")
    (root / ".env.example").write_text(f"MINIMAX_API_KEY={key()}\n")      # an example is never a source
    (home / ".minimax_key_tmp").write_text(k_tmp + "\n")
    got = dict((v, l) for l, v in _this_machines_real_keys(
        home=home, root=root, environ={"DEEPSEEK_API_KEY": k_var, "HOME": "/x"}, platform="darwin"))
    assert set(got) == {k_cfg, k_nested, k_env, k_tmp, k_var}, sorted(got.values())
    assert got[k_nested] == "app config.json:cloud.upload_token"
    # the non-mac location
    (home / ".pixcull").mkdir()
    (home / ".pixcull" / "config.json").write_text(json.dumps({"unsplash_access_key": k_cfg}))
    assert {k_cfg, k_tmp} == {v for _, v in _this_machines_real_keys(
        home=home, root=tmp_path / "empty", environ={}, platform="linux")}


def test_this_machines_real_keys_are_not_tracked(tracked_text):
    keys = _this_machines_real_keys()
    if not keys:
        pytest.skip("no real keys on this machine to compare against")
    hits = []
    for path, body in tracked_text:
        rel = path.relative_to(ROOT).as_posix()
        for label, value in keys:
            if value in body:
                ln = body.count("\n", 0, body.index(value)) + 1
                hits.append(f"{rel}:{ln}: the real value of {label} {_mask(value)}")
    assert not hits, ("a real key from this machine is in a tracked file — "
                      "remove it AND rotate it:\n" + "\n".join(hits))


def _git(*args: str) -> str:
    out = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    return out.stdout


def _commit_problems(where: str, text: str, keys) -> list[str]:
    out = [f"{where}:{ln}: {name} {shown}" for ln, name, shown in _secret_shapes(text)]
    for label, value in keys:
        if value in text:
            out.append(f"{where}: the real value of {label} {_mask(value)}")
    return out


def test_commit_messages_carry_no_secret():
    """A commit message is as public as the tree and no tree scan reads
    it. The token in the other repository's history was in one."""
    raw = _git("log", "--all", "--format=%H%x00%B%x1e")
    msgs = [r.strip("\n").split("\x00", 1) for r in raw.split("\x1e") if "\x00" in r]
    assert msgs, "read no commit messages — the git call is broken"
    keys = _this_machines_real_keys()
    hits = []
    for sha, body in msgs:
        hits += _commit_problems(f"commit message {sha[:10]}", body, keys)
    assert not hits, "secrets in commit messages:\n" + "\n".join(hits)


def test_lines_added_by_unpushed_commits_carry_no_secret():
    """Every line the commits about to be pushed add — including a key
    that one commit adds and a later one deletes, which the tree no
    longer shows and the remote would keep forever. CLAUDE.md runs
    `make preflight` after the release commit and before the push, which
    is the moment this has something to look at. With nothing unpushed
    (CI, or everything already out) it reads the commit under test."""
    shas = _git("rev-list", "HEAD", "--not", "--remotes").split() or [_git("rev-parse", "HEAD").strip()]
    keys = _this_machines_real_keys()
    hits = []
    for sha in shas:
        patch = _git("show", "--format=", "--unified=0", "--no-color", "--no-ext-diff",
                     "--diff-filter=AMR", "-m", "--first-parent", sha)
        added: dict[str, list[str]] = {}
        current = ""
        for line in patch.splitlines():
            if line.startswith("+++ "):
                current = line[4:].removeprefix("b/")
            elif line.startswith("+") and current and current != "tests/test_repo_hygiene.py":
                added.setdefault(current, []).append(line[1:])
        for rel, lines in added.items():
            hits += _commit_problems(f"{rel} (added by {sha[:10]})", "\n".join(lines), keys)
            hits += _key_assignments(rel, "\n".join(lines))
    assert not hits, ("secrets in lines the unpushed commits add — a push "
                      "publishes every commit, not just the last tree:\n" + "\n".join(hits))


def test_env_files_are_ignored():
    """`.env` and every variant of it; `.env.example` stays committable."""
    def ignored(p: str) -> bool:
        return subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", "--no-index", p],
                              capture_output=True).returncode == 0
    for p in (".env", ".env.local", ".env.production", ".env.staging", ".env.bak",
              "pixcull/.env", "scripts/.env.local"):
        assert ignored(p), f"{p} is not ignored"
    assert not ignored(".env.example"), ".env.example must stay committable"
    tracked = _git("ls-files").splitlines()
    bad = [f for f in tracked if re.search(r"(^|/)\.env(\.|$)", f) and "example" not in f]
    assert not bad, f"env files are tracked: {bad}"


def test_failure_messages_do_not_repeat_the_match():
    """The masking `_hits` does, checked on a value built at runtime."""
    secret = "s" + "k-" + "Q7fKz9Lm2Xv8Rt4Wb6Yc1Nd5Hg3Jp0Sa"
    corpus = [(ROOT / "docs" / "x.md", f"line one\nkey = {secret}\n")]
    out = _hits(corpus, _KEY_PREFIX_PAT)
    assert out and "docs/x.md:2" in out[0]
    assert secret not in out[0] and secret[8:20] not in out[0]


def test_no_personal_email(tracked_text):
    """Personal addresses go through the role alias hello@pixcull.dev.

    Vendor support addresses and obvious test stubs are allowed; a real
    personal mailbox is not.
    """
    allowed_domains = (
        "pixcull.dev",           # the role alias everything should use
        "anthropic.com",         # commit trailers
        "example.com", "example.org",
        "apple.com",             # Apple's public developer support address
        "chrischen.studio",      # release-signing identity; a GPG uid is
                                 # published by definition, not a leak
        "b.com", "x.com", "y.com",   # obvious test stubs
    )
    # `foo@2x.png` / `bar@4x.png` are retina asset names, not addresses.
    retina = re.compile(r"@\d+x\.(png|jpg|webp|svg)$", re.I)
    pat = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
    hits = []
    for path, body in tracked_text:
        rel = path.relative_to(ROOT).as_posix()
        if rel == "tests/test_repo_hygiene.py":
            continue
        for i, line in enumerate(body.splitlines(), 1):
            for m in pat.finditer(line):
                if retina.search(m.group(0)):
                    continue
                if not m.group(1).lower().endswith(allowed_domains):
                    # masked: a public CI log must not republish the address
                    hits.append(f"{rel}:{i}: {m.group(0)[:2]}…@{m.group(1)}")
    assert not hits, ("non-alias email addresses (use hello@pixcull.dev):\n"
                      + "\n".join(hits))


# ── files that must never be tracked ──────────────────────────────────

def test_private_files_are_not_tracked():
    names = {"MARKET_ANALYSIS_V10.md", ".claude/launch.json"}
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files"],
                             capture_output=True, text=True).stdout.split("\n")
    bad = [f for f in tracked
           if f and (Path(f).name in names or f in names)]
    assert not bad, f"private files are tracked: {bad}"


# ── the accepted exception, written down so it stays deliberate ───────

def test_canon_autofilenames_remain_the_reviewed_exception():
    """`3J0A####.JPG` is Canon's own sequential naming, not a person.

    The owner reviewed this class on 2026-05-29 and accepted it as
    non-PII.  It appears in ground-truth CSVs, their test fixtures, and
    the docs that quote them.  This test does not forbid it — it records
    that the exception is a decision, and fails if it ever spreads into
    a *photographer-named* file, which must stay sha1-hashed.

    Kept adjacent to the rules above so a future reader finds the ruling
    instead of assuming the pattern was simply missed.
    """
    pat = re.compile(r"3J0A\d{4}")
    out = subprocess.run(["git", "-C", str(ROOT), "grep", "-l", "-E",
                          pat.pattern], capture_output=True, text=True)
    files = {f for f in out.stdout.split("\n") if f}
    # Everything carrying it must be data, a fixture, or docs quoting one.
    for f in files:
        assert (f.endswith((".csv", ".jsonl"))
                or f.startswith(("docs/", "tests/", "pixcull/"))
                or f in ("README.md", "modelscope/README.md")), (
            f"Canon filenames appeared somewhere unreviewed: {f}")


def test_no_eval_report_with_real_filenames(tracked_text):
    """v2.53 — the eval report must not become a tracked file.

    It lists real photograph filenames next to M3's descriptions of what
    is in them. That is a photographer's client work twice over: the
    naming scheme and the subject matter. The aggregate numbers are safe
    and belong in the README; the per-row table does not leave the
    machine that produced it.
    """
    # v2.55.2 — prefix, not equality. `--out` takes any path, and the
    # first run that passed `docs/M3-EVAL-canon200.md` cleared an exact
    # match without noticing. A rule written for one filename only ever
    # guards that filename.
    bad = [str(p) for p, _ in tracked_text
           if (p.name.startswith("M3-EVAL") and p.suffix == ".md")
           or p.name.endswith("-review.html")]
    assert not bad, (
        "eval output is tracked: " + ", ".join(bad) +
        "\nThese name real photographs and describe their contents. Keep "
        "them gitignored and quote only the aggregate numbers.")


def test_no_money_amounts(tracked_text):
    """No currency figures in the public tree.

    Not a style rule.  Prices had accumulated across READMEs, six
    charters, a dozen code comments, a test docstring and a script
    header — what the owner paid to run a measurement, what a vendor
    charges per photo, what a competitor charges per month.  Nobody
    audits a number that was already there, which is how they got there:
    every one arrived in a diff that was about something else.

    Removing them once does not keep them out; only a lint does.  Note
    what this does NOT forbid — the rate table in ``llm_budget`` and the
    estimator that quotes a user their own bill before a run are code
    that computes, not documentation that discloses, and they carry no
    currency markup for this pattern to catch.
    """
    money = re.compile(
        r"¥\s*\d"                          # ¥12, ¥ 12
        # `元` only as the currency: `元素` is "element" and `元数据`
        # is "metadata", and "~30 元素" is a DOM-node count.
        r"|\d[\d,.]*\s*(?:CNY|yuan|元(?![素数]))"
        r"|\$\s*\d+\.\d"                   # $0.03
        r"|\$\s*\d{2,}"                    # $99
        r"|\$\s*\d+\s*[kK]\b"              # $10k
        r"|\$\s*\d+\s*/"                   # $0/month
    )
    hits = []
    for path, body in tracked_text:
        rel = path.relative_to(ROOT).as_posix()
        if rel == "tests/test_repo_hygiene.py":
            continue
        for i, line in enumerate(body.splitlines(), 1):
            m = money.search(line)
            if m:
                hits.append(f"{rel}:{i}: {line.strip()[:100]}")
    assert not hits, (
        "currency amounts in tracked files — say 'paid, annual' or "
        "'billed per image' instead of naming a figure:\n" + "\n".join(hits))


def test_a_module_claiming_a_user_facing_surface_has_a_caller():
    """v2.73 — "advertised but unreachable", caught at the source.

    `counterfactual.py` said in its own docstring that it "surfaces in
    the Inspector as `+0.08 if rule-of-thirds`". Nothing in
    `pixcull/report/`, `pixcull/pipeline/` or `cli.py` had ever
    referenced it. The claim outlived every audit because a docstring is
    not executable and nothing read it.

    The USER-GUIDE promised the same feature to photographers as one of
    three transparency layers, for years.

    So: if a scoring module's docstring names a place in the UI, some
    product code has to import it. A module may be dead, and a module may
    claim a surface — it may not do both.
    """
    import re

    scoring = ROOT / "pixcull/scoring"
    consumers = [ROOT / "pixcull/report", ROOT / "pixcull/pipeline",
                 ROOT / "pixcull/cli.py"]
    haystack = []
    for c in consumers:
        if c.is_file():
            haystack.append(c.read_text(encoding="utf-8"))
        else:
            for f in c.rglob("*.py"):
                haystack.append(f.read_text(encoding="utf-8"))
    blob = "\n".join(haystack)

    # Words that mean "a person sees this".
    surface = re.compile(
        r"surfaces? in the (Inspector|lightbox|report|UI)"
        r"|renders? in the (Inspector|lightbox|report)"
        r"|shown in the (Inspector|lightbox|report)", re.I)

    orphans = []
    for f in sorted(scoring.glob("*.py")):
        if f.name.startswith("_"):
            continue
        head = f.read_text(encoding="utf-8")[:4000]
        if not surface.search(head):
            continue
        if f.stem not in blob:
            orphans.append(f.name)
    assert not orphans, (
        "these modules claim a place in the UI and nothing in report/, "
        f"pipeline/ or cli.py imports them: {orphans}")
