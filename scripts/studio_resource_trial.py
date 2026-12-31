"""Profile actual Studio batches in a self-contained, generated local project."""

from __future__ import annotations

import argparse
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from pixcull import license, studio, users
from pixcull.scoring.studio import DEFAULT


def trial(count, mode):
    if not 12 <= count <= 1000:
        raise ValueError("请选择 12–1000 张测试图片")
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(studio, "_base", lambda: Path(tmp).resolve() / "studio"),
        patch.object(users, "_app_data_root", lambda: Path(tmp)),
        patch.object(license, "check_quota", lambda n: (True, "")),
        patch.object(license, "increment_usage", lambda n: n),
    ):
        folder = Path(tmp).resolve() / "stimuli"
        folder.mkdir()
        with Image.effect_mandelbrot((960, 720), (-2, -1.5, 1, 1.5), 25) as base:
            for i in range(count):
                base.putpixel((i % 960, i // 960), 127)
                base.save(folder / f"{i:04}.jpg")
        uid = studio.create("personal", folder)

        def act(action, **kw):
            return studio.command({"id": uid, "action": action, **kw})

        act("thumbPolicy", mode=mode, mib=8, parallel=4, order="recent")
        start = act("start", settings=DEFAULT | {"count": 6}, revision=0)
        cpu, wall = time.process_time(), time.monotonic()
        steps = idle = done = 0
        while True:
            update = act("step", task=start["task"], adaptive=True)
            steps += 1
            if update.get("pauseReason"):
                # An in-flight batch may already have saved part of its work.
                done = update["done"]
                break
            if update["done"] <= done:
                raise RuntimeError("任务无进展")
            done = update["done"]
            if "rows" in update:
                if done != count or not update["applied"]:
                    raise RuntimeError("检测未完成")
                break
            rest = update.get("restMs", 0) / 1000
            time.sleep(rest)
            idle += rest
        seconds = time.monotonic() - wall
        consumed = time.process_time() - cpu
        return {
            "mode": mode,
            "measured": done,
            "requested": count,
            "pauseReason": update.get("pauseReason"),
            "selected": None if update.get("pauseReason") else update["summary"]["selected"],
            "steps": steps,
            "idleSeconds": round(idle, 2),
            "seconds": round(seconds, 2),
            "cpuSeconds": round(consumed, 2),
            "meanProcessCPU": round(100 * consumed / seconds, 1),
        }


def observe(mode, *, clock=time.monotonic, sleep=time.sleep, probe=None):
    """Read the same resource gate as the workbench without starting a photo job."""
    from pixcull import studio_resources, studio_thumbnails

    samples = []
    last = (None, None)

    def read():
        nonlocal last
        last = (probe or studio_resources.sample)()
        return last

    gate = studio_resources.Budget(probe=read, clock=clock)
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(studio, "_base", lambda: Path(tmp).resolve() / "studio"),
        patch.object(users, "_app_data_root", lambda: Path(tmp)),
        patch.object(studio, "budget", gate),
        patch.object(studio_thumbnails, "budget", gate),
        patch.object(studio_thumbnails, "pool", studio_thumbnails.ThumbnailPool()),
    ):
        uid = studio.create("personal", uploads=[{"name": "probe.jpg", "size": 1, "time": "0"}])
        gate.configure(studio._project(uid), mode)
        cpu, start = time.process_time(), clock()
        for attempt in range(7):
            if attempt:
                sleep(3)
            state = studio.command({"action": "thumbStatus", "id": uid})
            samples.append(
                {
                    "seconds": round(clock() - start, 3),
                    "loadPerCore": round(last[0], 3) if last[0] is not None else None,
                    "memoryPressure": last[1],
                    "pauseReason": state["analysisPause"],
                    **state["resources"],
                }
            )
        return {
            "mode": mode,
            "observeOnly": True,
            "samples": samples,
            "cpuSeconds": round(time.process_time() - cpu, 4),
            "pauseReason": samples[-1]["pauseReason"],
        }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    options = cli.add_mutually_exclusive_group()
    options.add_argument("--count", type=int, default=120)
    options.add_argument(
        "--observe-only",
        action="store_true",
        help="只读取工作台的资源与暂停条件，间隔 3 秒共 7 次。不读取照片或运行模型。",
    )
    cli.add_argument("--mode", choices=("quiet", "auto"), default="quiet")
    args = cli.parse_args()
    result = observe(args.mode) if args.observe_only else trial(args.count, args.mode)
    print(json.dumps(result))
    if not args.observe_only and result["pauseReason"]:
        raise SystemExit(2)
