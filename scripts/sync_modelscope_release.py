"""Mirror a built PixCull wheel and source distribution. Offline by default."""

import argparse
import hashlib
import os
import re
import time
import tomllib
import urllib.request
from pathlib import Path


def prepare(directory: Path):
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    version = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Expected a numbered release")
    prefix = f"pixcull-{version}"
    paths = [directory / (prefix + ext) for ext in ("-py3-none-any.whl", ".tar.gz")]
    sums = directory / "SHA256SUMS"
    sums.write_text(
        "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in paths),
        encoding="ascii",
    )
    return f"releases/{version}", [*paths, sums]


def publish(prefix, paths):
    from modelscope.hub.api import HubApi

    repo = "haozi667788/pixcull"
    api = HubApi()
    token = os.environ["MODELSCOPE_API_TOKEN"]
    try:
        api.login(token)
    except TypeError:
        api.login(access_token=token)

    for path in paths:
        rel = f"{prefix}/{path.name}"
        url = f"https://www.modelscope.cn/models/{repo}/resolve/master/{rel}"
        data = path.read_bytes()
        for attempt in range(4):
            if attempt:
                time.sleep(2**attempt)
            try:
                with urllib.request.urlopen(url, timeout=60) as response:
                    if response.read(len(data) + 1) == data:
                        print(f"Verified {rel} ({len(data)} bytes)")
                        break
            except OSError:
                pass
            if attempt < 3:
                try:
                    api.upload_file(
                        path_or_fileobj=str(path),
                        path_in_repo=rel,
                        repo_id=repo,
                        repo_type="model",
                        revision="master",
                        commit_message=f"Publish {rel}",
                        disable_tqdm=True,
                    )
                except Exception as exc:
                    # An already committed upload can time out. Check remote bytes next.
                    print(f"{rel} upload returned {type(exc).__name__}")
        else:
            raise RuntimeError(f"Could not verify {rel}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    prefix, files = prepare(args.directory)
    print(files[-1].read_text(encoding="ascii"), end="")
    if args.publish:
        try:
            publish(prefix, files)
        except Exception as exc:
            raise SystemExit(
                f"ModelScope release verification failed ({type(exc).__name__})"
            ) from None
