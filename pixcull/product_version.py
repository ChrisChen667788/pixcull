"""Version parsing shared by the local UI, release checks and macOS build."""

from __future__ import annotations

import re
from dataclasses import dataclass

_PATTERN = re.compile(
    r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:(\.dev|a|b|rc)([1-9][0-9]*))?"
)
_CHANNELS = {".dev": "开发版", "a": "内部测试版", "b": "测试版", "rc": "候选版", "": "正式版"}


@dataclass(frozen=True)
class ProductVersion:
    number: str
    channel: str = ""
    iteration: int = 0

    @classmethod
    def parse(cls, version: str) -> ProductVersion:
        found = _PATTERN.fullmatch(version)
        if not found:
            raise ValueError("Expected X.Y.Z with an optional .devN, aN, bN or rcN suffix")
        x, y, z, stage, n = found.groups()
        return cls(f"{x}.{y}.{z}", stage or "", int(n or 0))

    @property
    def raw(self):
        return self.number + (f"{self.channel}{self.iteration}" if self.channel else "")

    @property
    def display(self):
        return f"{self.number} · {_CHANNELS[self.channel]}" + (
            f" {self.iteration}" if self.channel else ""
        )

    @property
    def mac_build(self):
        # Keep a monotone order between dev, a, b, rc and the stable build.
        # Scope to 4.x and newer; existing appcast records retain their old scheme.
        major, minor, patch = map(int, self.number.split("."))
        if major < 4 and not self.channel:
            return self.number
        if self.iteration > 199:
            raise ValueError("A preview build sequence may contain at most 199 builds")
        order = list(_CHANNELS).index(self.channel) * 200 + self.iteration
        return f"{major}.{minor}.{patch * 1000 + order}"

    def require_release(self, tag=None):
        if self.channel:
            raise ValueError("A development or preview build cannot be published as stable")
        if tag is not None and tag != f"v{self.number}":
            raise ValueError(f"Expected release tag v{self.number}")
        return self.number
