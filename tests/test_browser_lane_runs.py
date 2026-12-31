"""v3.42 — the browser tests were green because they never ran.

Three files drive a real chromium: `test_visual_smoke.py`,
`test_lightbox_stability.py`, `test_client_present.py`.  Each opens with
`pytest.importorskip("playwright.sync_api")`, which is right on a
maintainer's laptop and wrong on a runner — playwright was never
installed on one, so all three skipped on every push since they were
written.  `test_lightbox_stability.py` even said so in its own
docstring: "the same launch-a-real-chromium path as test_visual_smoke
(which is green in CI)".  test_visual_smoke was green in CI because it
did nothing.

Fourth instance of skip-as-a-pass here (ffmpeg in v2.45, two model
lanes, exiftool in v3.41), so the guard reads the parsed workflow rather
than the file's text — a comment saying the word "playwright" must not
be able to satisfy it.
"""
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parent.parent
BROWSER_TESTS = ("tests/test_studio_browser.py",
                 "tests/test_interface.py",
                 "tests/test_studio_replay.py",
                 "tests/test_visual_smoke.py",
                 "tests/test_lightbox_stability.py",
                 "tests/test_client_present.py",
                 # v3.45 — rasterizes every README image and counts the
                 # colours, because the hero demo shipped as 921,600
                 # pixels of pure black and nothing was looking.
                 "tests/test_readme_images_render.py",
                 # v3.73 — compares design-system/tokens.json against the
                 # colours a browser actually paints, in both themes. It
                 # found fifteen of sixteen role tokens holding a palette
                 # the product replaced, and no hermetic check could have:
                 # the values are computed with relative oklch().
                 "tests/test_design_system_matches_the_product.py",
                 # v3.104 — measures text on the accent in both themes;
                 # white on champagne was 1.95:1 on every primary button.
                 "tests/test_text_on_accent_is_legible.py")


def _workflow() -> dict:
    return yaml.safe_load(
        (ROOT / ".github" / "workflows" / "tests.yml").read_text("utf-8"))


def _run_script(job: dict) -> str:
    """Every `run:` in the job, joined. Comments inside a run block are
    shell comments and are stripped, so prose cannot satisfy a check."""
    out = []
    for step in job.get("steps", []):
        for line in str(step.get("run", "")).splitlines():
            out.append(line.split("#", 1)[0])
    return "\n".join(out)


def test_a_job_installs_playwright_and_a_browser():
    jobs = _workflow()["jobs"]
    assert "browser" in jobs, "no browser lane in CI"
    script = _run_script(jobs["browser"])
    assert "pip install playwright" in script
    assert "playwright install" in script and "chromium" in script


def _pytest_arguments(script: str) -> set:
    """Every path handed to a `pytest` invocation, following backslash
    continuations.

    v3.73 fixup — this used to be `f in script`, and a filename appended
    to the end of a continued command WITHOUT the trailing backslash
    satisfies that check while the shell treats it as a command of its
    own. That is what shipped: the lane exited 126 with "Permission
    denied", pytest never received the file, and the step that proves a
    browser launched never ran. Substring presence is not invocation.
    """
    joined, args, in_pytest = [], set(), False
    for raw in script.splitlines():
        line = raw.strip()
        if not in_pytest:
            if line.startswith("pytest ") or line.startswith("python -m pytest"):
                in_pytest = True
                joined = [line]
            else:
                continue
        else:
            joined.append(line)
        if not line.endswith("\\"):
            whole = " ".join(x.rstrip("\\").strip() for x in joined)
            args.update(w for w in whole.split() if w.endswith(".py"))
            in_pytest = False
    return args


def test_that_job_runs_all_three_browser_files():
    """Named individually. A glob would quietly drop the next one."""
    script = _run_script(_workflow()["jobs"]["browser"])
    args = _pytest_arguments(script)
    assert args, "the browser lane runs no pytest invocation"
    missing = [f for f in BROWSER_TESTS if f not in args]
    assert not missing, (
        f"browser lane does not pass these to pytest: {missing}. "
        f"It invokes: {sorted(args)}")


def test_browser_groups_partition_the_same_ordered_suite():
    job = _workflow()["jobs"]["browser"]
    groups = job["strategy"]["matrix"]["group"]
    assert groups == list(range(1, len(groups) + 1))
    assert job["strategy"]["fail-fast"] is False
    script = _run_script(job)
    assert "pytest-split==" in script
    assert f"--splits {len(groups)} --group " + "${{ matrix.group }}" in script
    assert "-p no:randomly" in script


def test_the_lane_proves_a_browser_actually_launched():
    """Tied to something the skip path cannot satisfy.

    Without this the lane could install nothing, every file could skip
    on the missing import, and the tick would be green again — which is
    the exact failure this version exists to end.
    """
    script = _run_script(_workflow()["jobs"]["browser"])
    assert "chromium.launch()" in script


def test_the_browser_files_are_still_the_browser_files():
    """A new playwright test that nobody adds to the lane is the same
    bug wearing a different name."""
    # v3.73 — matched on the raw text once, so a file that merely
    # MENTIONED playwright in a docstring ("the render-based one lives in
    # the browser lane and skips without playwright") was reported as a
    # browser test. This repository keeps finding guards satisfied by
    # their own prose; this was the same thing inverted, a guard tripped
    # by it. Parse for a real import instead.
    import ast

    def _drives_playwright(path):
        try:
            tree = ast.parse(path.read_text("utf-8"))
        except SyntaxError:
            return False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(a.name.split(".")[0] == "playwright" for a in node.names):
                    return True
            elif isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[0] == "playwright":
                    return True
            elif isinstance(node, ast.Call):
                fn = node.func
                name = getattr(fn, "attr", getattr(fn, "id", ""))
                if name == "importorskip" and node.args:
                    arg = node.args[0]
                    if isinstance(arg, ast.Constant) and \
                            str(arg.value).split(".")[0] == "playwright":
                        return True
        return False

    found = sorted(f"tests/{p.name}" for p in (ROOT / "tests").glob("test_*.py")
                   if _drives_playwright(p))
    # This file is no longer in the expected set: it reads the workflow
    # and never launches anything. Under the old substring match it
    # matched itself, which is the kind of self-inclusion that makes a
    # list look maintained when it is not.
    assert found == sorted(BROWSER_TESTS), (
        "a file drives playwright and is not in the CI browser lane: "
        f"{sorted(set(found) - set(BROWSER_TESTS))}")
