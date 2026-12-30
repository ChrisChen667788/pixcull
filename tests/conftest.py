from pathlib import Path

import pytest
from PIL import Image


@pytest.fixture
def sample_image():
    """Synthetic 512x512 RGB image — no network / disk dependency."""
    import numpy as np
    arr = (np.random.rand(512, 512, 3) * 255).astype("uint8")
    return Image.fromarray(arr)


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"


@pytest.fixture
def temporary_issuer(tmp_path, monkeypatch):
    from pathlib import Path
    import pixcull.license as verifier
    from cryptography.hazmat.primitives import serialization as fmt
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    key = Ed25519PrivateKey.generate()
    pem = tmp_path / ".config/pixcull-issuer/private.pem"
    pem.parent.mkdir(parents=True)
    pem.write_bytes(key.private_bytes(fmt.Encoding.PEM, fmt.PrivateFormat.PKCS8, fmt.NoEncryption()))
    monkeypatch.setattr(verifier, "_VERIFY_KEY", key.public_key().public_bytes_raw())
    return pem
