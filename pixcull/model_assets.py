"""v3.44 — where a model file actually lives.

`RescorerConfig.model_path` has always defaulted to
`models/rescorer_v1.joblib`, which is relative to the working directory.
Inside a git checkout that resolves. After `pip install pixcull` it
never does, and the eight artifacts were not in the wheel either, so
every PyPI user has been running rule-only since the rescorer shipped —
loudly (`load_rescorer` prints `— running rule-only` to stderr) but
unmentioned by a README that lists the learned head as something you
get. Found by v3.38's reachability column.

The artifacts now live inside the package. The working-directory path
still wins when it exists, because that is where `scripts/train_*.py`
write and a photographer's own retrained head must beat the one we
shipped.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from functools import lru_cache
from pathlib import Path

#: The copies that ship in the wheel.
PACKAGED_MODELS = Path(__file__).resolve().parent / "models"


# A weight-free installation may use an explicitly selected, locally held
# set. Pins identify supported bytes only, never permission to publish them.
_LOCAL_PINS = {
    "detectors/_models/blaze_face_short_range.tflite": (
        229746, "b4578f35940bf5a1a655214a1cce5cab13eba73c1297cd78e1a04c2380b0152f",
    ),
    "detectors/_models/face_landmarker.task": (
        3758596, "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
    ),
    "models/rescorer_axis_aesthetic.joblib": (
        283965, "5837b0b2a0d6b13e99739fc0d3ffd8f541d46f286029cec5f544423b291b1a12",
    ),
    "models/rescorer_axis_composition.joblib": (
        288559, "3e50c7f2dd9e16c8510c990fa07fde65994fc38fad441a18288fcf39e477a297",
    ),
    "models/rescorer_axis_light.joblib": (
        275561, "3fee9ab651b03a8f7b2c88cc8c2212c45eacdf85b33e224c398bea18ce842f5e",
    ),
    "models/rescorer_axis_meta.json": (
        904, "fb1cf19d9a74f7ed6d0509c3c62a35e0a9024b425abb428e11183382824f4a92",
    ),
    "models/rescorer_axis_moment.joblib": (
        275674, "18fd9a836528b2226e7c96c60571b88f4925d0466de30483d12b580c13071f7d",
    ),
    "models/rescorer_axis_subject.joblib": (
        284523, "fb8d52bd9e4f36a7ec0561208f713702371a562c6c2ad6070e24a22e34d77648",
    ),
    "models/rescorer_axis_technical.joblib": (
        278813, "b5e8d3678087212bd622ed22c5ef4c13b07225e95a6c31427b7fca5aa8b6e221",
    ),
    "models/rescorer_v1.joblib": (
        139129, "609a0c3bb0a6c6fa2ee346dc31e30de3469d96c67ee3950f078efdbf17d28e32",
    ),
}


@lru_cache(maxsize=10)
def _private_copy(root: str, key: str):
    """Read at most the known length. Load only an immutable snapshot of those bytes."""
    pin = _LOCAL_PINS.get(key)
    directory = Path(root)
    if not pin or not directory.is_absolute():
        return None
    size, digest = pin
    source = directory / key
    try:
        if source.resolve(strict=True) != source or not source.is_file():
            return None
        with source.open("rb") as stream:
            content = stream.read(size + 1)
        if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
            return None
        # Never pass the original path to joblib after validation. Another
        # writer or a remount could replace it between the check and loading.
        holder = tempfile.TemporaryDirectory(prefix="pixcull-asset-")
        cached = Path(holder.name) / source.name
        cached.write_bytes(content)
        cached.chmod(0o400)
        return holder, cached
    except (OSError, ValueError, RuntimeError):
        return None


def _optional_file(default: Path, key: str) -> Path:
    root = os.environ.get("PIXCULL_LOCAL_ASSETS")
    if not root or default.is_file():
        return default
    copy = _private_copy(root, key)
    return copy[1] if copy else default


def face_asset(name: str) -> Path:
    return _optional_file(
        Path(__file__).parent / "detectors" / "_models" / name, "detectors/_models/" + name
    )


def resolve(path: Path | str | None) -> Path | None:
    """Return where to actually read ``path`` from.

    Order: an absolute path as given; a relative path that exists in the
    working directory (a checkout, or a head the user trained); then the
    packaged copy of the same filename. When none of those exist the
    original is returned unchanged, so the caller's "not found" message
    still names what the user asked for rather than an internal path.
    """
    if path is None:
        return None
    p = Path(path)
    if p.is_absolute() or p.exists():
        return p
    packaged = PACKAGED_MODELS / p.name
    if p.parent == Path("models"):
        packaged = _optional_file(packaged, p.as_posix())
    return packaged if packaged.is_file() else p


# v3.44.1 — there is deliberately no directory-level version of this.
# The first cut had one, and it asked whether `models/` existed rather
# than whether the file did. In a checkout that directory exists and is
# empty, so it shadowed all six packaged per-axis models and a real run
# produced no `model_<axis>_stars`. Resolve one file at a time.


#: Failures of the local load that say nothing about whether the model is
#: cached. Deliberately a short deny-list rather than an allow-list of
#: cache-miss types: a first run on a cold cache must reach the network
#: whatever shape `transformers` gives the miss in a given version.
_NOT_A_CACHE_MISS = (MemoryError, TypeError)


def from_pretrained(cls, name: str, **kwargs):
    """``cls.from_pretrained(name)``, reading the copy on disk first.

    v3.64 — the product's first claim is that it runs on your machine.
    It did not. `transformers` contacts the hub before it will use a
    model it already has: with the weights sitting in
    ``~/.cache/huggingface`` and the network away, every frame failed
    with

        OSError: Can't load processor for 'openai/clip-vit-base-patch32'

    and the run ended `Analyzed 0/32 images`. v3.64 made it fall back to
    the disk after the network attempt failed.

    v3.89 — that still paid for the attempt, every time. Blocking the
    socket layer on a warm cache and running 32 photos: 48 connection
    attempts, all from here, CLIP and DINOv2 in each of four workers. A
    refused connection fails at once; an unanswered one waits for the OS
    connect timeout, about 21 s on Windows, which is issue #3: 149 s for
    nothing on a machine with every model on disk.

    So the disk comes first and the network is for a model that is not
    there. Reading the cache first also means a model cannot change
    between two runs of the same folder because the hub published a new
    revision — the verdict follows the model, and v3.84 spent a release
    making verdicts reproducible. To update a cached model, delete it from
    the hub cache (or ``huggingface-cli download <name>``) and run again.
    """
    # Loading a cached `.bin` checkpoint makes `transformers` start a
    # background thread that asks the hub to convert the repo to
    # safetensors "for next time" — `local_files_only` does not stop it,
    # only offline mode or this flag does. A local-first tool should not
    # be triggering conversion jobs on someone else's servers, and on a
    # machine with no network it is one more connection that times out.
    # setdefault: an explicit value in the user's environment wins.
    os.environ.setdefault("DISABLE_SAFETENSORS_CONVERSION", "1")
    if kwargs.get("local_files_only"):
        return cls.from_pretrained(name, **kwargs)
    # An explicit ``local_files_only=False`` would collide with the one
    # passed below, raise TypeError, and be caught as a cache miss.
    kwargs = {k: v for k, v in kwargs.items() if k != "local_files_only"}
    try:
        return cls.from_pretrained(name, local_files_only=True, **kwargs)
    except _NOT_A_CACHE_MISS:
        # The model is on disk and loading it failed for a reason the
        # network cannot fix. Retrying online would, with no network,
        # report "could not reach the hub" for a machine out of memory.
        raise
    except Exception as not_on_disk:    # noqa: BLE001 — any cache-miss shape
        try:
            return cls.from_pretrained(name, **kwargs)
        except Exception as network:    # noqa: BLE001
            # Not cached and not downloadable. The network error names
            # what the user has to fix, so it is the one raised; the cache
            # miss rides along as the cause.
            raise network from not_on_disk
