"""Local review queue and lossless delivery preflight for one finished run."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import shutil
import tempfile
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from pixcull.annotations import DECISIONS, decision_for, decision_overrides
from pixcull.client_picks import picked_filenames
from pixcull.io.formats import ALL_EXTS
from pixcull.io.xmp import decision_to_xmp, read_xmp, sidecar_path

SCHEMA = "pixcull.review.v1"


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def key(name):
    return unicodedata.normalize("NFC", name).casefold()


def check_name(name):
    if not name or name in {".", ".."} or any(c in name for c in "/\\\0"):
        raise ValueError("Expected plain filenames in review inputs")
    return name


def inspect_source(row, path, naming, deep, hashes):
    problems = row["issues"]
    if not path or not path.is_file():
        problems.append("missing")
        return
    if (
        path.name != Path(row["name"]).name
        or path.is_symlink()
        or path.suffix.lower() not in ALL_EXTS | {".webp", ".bmp"}
    ):
        problems.append("source_mismatch")
        return
    try:
        row["bytes"] = path.stat().st_size
        with path.open("rb") as stream:
            if not stream.read(1):
                problems.append("empty")
                return
        if hashes:
            row["sha256"] = digest(path)
    except OSError:
        problems.append("unreadable")
        return
    if deep:
        if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"):
            from PIL import Image

            try:
                with Image.open(path) as image:
                    image.load()
                row["decode"] = "ok"
            except (ValueError, SyntaxError, OSError, Image.DecompressionBombError):
                problems.append("decode_failed")
        else:
            row["decode"] = "unsupported"
    side = sidecar_path(path, naming)
    if side.exists():
        meta = read_xmp(path, naming)
        stars, color = decision_to_xmp(row["decision"])
        if meta["rating"] and meta["rating"] != stars:
            problems.append("star_conflict")
        if meta["color_label"] and meta["color_label"] != color:
            problems.append("label_conflict")


def compare(report, previous):
    if isinstance(previous, dict) and previous.get("filtered"):
        raise ValueError("Comparison requires an unfiltered report")
    if not isinstance(previous, dict) or previous.get("schema") != SCHEMA:
        raise ValueError("Expected pixcull.review.v1 JSON")

    project = report.get("commission", {}).get("project")
    if project != previous.get("commission", {}).get("project"):
        raise ValueError("Comparison requires reports from the same project")

    def index(data):
        rows = data.get("rows")
        if not isinstance(rows, list) or not all(
            isinstance(r, dict) and isinstance(r.get("name"), str) for r in rows
        ):
            raise ValueError("Invalid review rows")
        if project:
            result = {check_name(r.get("photo_id")): r for r in rows}
        else:
            result = {check_name(r["name"]): r for r in rows}
        if len(result) != len(rows):
            raise ValueError("Ambiguous names in comparison")
        return result

    old, new = index(previous), index(report)
    changes = {"added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys())}
    for field in ("decision", "sha256", "selected"):
        changes[field] = [
            name
            for name in sorted(old.keys() & new.keys())
            if old[name].get(field) is not None
            and new[name].get(field) is not None
            and old[name][field] != new[name][field]
        ]
    return changes


def read_scores(root):
    with (root / "scores.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        if not {"filename", "decision"}.issubset(fields) or len(set(fields)) != len(fields):
            raise ValueError("Expected unique columns including filename and decision")
        for raw in reader:
            if None in raw or None in raw.values():
                raise ValueError(f"Malformed record on line {reader.line_num}")
            yield raw, reader.line_num


def review(
    root,
    paths,
    *,
    scope="keep",
    naming="lightroom",
    threshold=None,
    margin=0.05,
    deep=False,
    hashes=False,
    limit=None,
    assets=None,
):
    if scope not in ("keep", "client", "union"):
        raise ValueError("scope: keep, client or union")
    if naming not in ("lightroom", "darktable"):
        raise ValueError("naming: lightroom or darktable")
    if not 0 <= margin <= 1 or (threshold is not None and not 0 <= threshold <= 1):
        raise ValueError("threshold and margin must lie in [0,1]")
    overrides = decision_overrides(root)
    picks = picked_filenames(root)
    rows = []
    groups = defaultdict(list)
    for raw, line_number in read_scores(root):
        name = raw["filename"]
        if assets is None:
            check_name(name)
        elif name not in assets:
            raise ValueError("Unregistered photo in scores.csv")
        original = raw["decision"].strip()
        if original not in DECISIONS or name != name.strip():
            raise ValueError(f"Invalid verdict or padded name on line {line_number}")
        decision = decision_for(raw, overrides)
        client = name in picks
        selected = (scope != "client" and decision == "keep") or (scope != "keep" and client)
        flags = [f.strip() for f in raw.get("flags", "").split("|") if f.strip()]
        try:
            score = float(raw.get("score_final", ""))
            if not math.isfinite(score):
                score = None
        except ValueError:
            score = None
        issues = []
        if client and decision != "keep":
            issues.append("client_conflict")
        if decision == "maybe":
            issues.append("maybe")
        if name not in overrides:
            issues.append("unreviewed")
        elif original != decision:
            issues.append(
                "rescued" if decision == "keep" else "rejected" if decision == "cull" else "changed"
            )
        if flags:
            issues.append("technical")
        if threshold is not None and score is not None and abs(score - threshold) <= margin + 1e-12:
            issues.append("borderline")
        row = {
            "name": name,
            "original": original,
            "decision": decision,
            "client": client,
            "selected": selected,
            "score": score,
            "scene": raw.get("scene") or "unknown",
            "flags": flags,
            "issues": issues,
            "bytes": 0,
        }
        if assets is not None:
            asset = assets[name]
            row.update(
                photo_id=asset["photo_id"],
                output_name=asset["output_name"],
                sha256=asset["sha256"],
                wedding_moment=raw.get("wedding_moment", "").strip(),
            )
        inspect_source(row, paths.get(name), naming, deep, hashes)
        rows.append(row)
        group = raw.get("cluster_id", "").strip()
        if group.lower() not in ("", "-1", "none", "nan", "-1.0"):
            row["burst"] = group
            groups[group].append(row)
    if not rows:
        raise ValueError("No frames in scores.csv")
    for members in groups.values():
        keeps = sum(r["decision"] == "keep" for r in members)
        if len(members) > 1 and keeps != 1:
            for member in members:
                member["issues"].append("burst_empty" if not keeps else "burst_multiple")
    chosen = [r for r in rows if r["selected"]]
    names = {r["name"] for r in rows}
    missing = sorted(picks - names)
    orphan = sorted(overrides.keys() - names)
    if assets is None:
        for unknown in missing + orphan:
            check_name(unknown)
    blockers = set()
    if not chosen:
        blockers.add("empty_selection")
    if missing:
        blockers.add("unknown_pick")
    for pool, field, transform, reason in (
        (rows, "name", key, "name_collision"),
        (
            chosen,
            "output_name" if assets is not None else "name",
            lambda n: key(sidecar_path(Path(n), naming).name),
            "sidecar_collision",
        ),
        (chosen, "sha256", str, "duplicate_content"),
    ):
        counts = Counter(transform(r[field]) for r in pool if r.get(field))
        for row in pool:
            if row.get(field) and counts[transform(row[field])] > 1:
                row["issues"].append(reason)
                if reason == "name_collision":
                    blockers.add(reason)
    for row in chosen:
        blockers.update(
            set(row["issues"])
            & {
                "missing",
                "unreadable",
                "empty",
                "decode_failed",
                "source_mismatch",
                "client_conflict",
                "sidecar_collision",
            }
        )
    total = sum(r["bytes"] for r in chosen)
    if limit is not None and total > limit:
        blockers.add("over_budget")
    rows.sort(
        key=lambda r: (
            "client_conflict" not in r["issues"],
            "maybe" not in r["issues"],
            "borderline" not in r["issues"],
            "unreviewed" not in r["issues"],
            key(r["name"]),
            r["name"],
        )
    )
    return {
        "schema": SCHEMA,
        "scope": scope,
        "naming": naming,
        "rows": rows,
        "selected": len(chosen),
        "total_bytes": total,
        "blockers": sorted(blockers),
        "missing_picks": missing,
        "orphan_reviews": orphan,
        "scenes": dict(Counter(r["scene"] for r in rows)),
        "counts": dict(Counter(issue for r in rows for issue in r["issues"])),
    }


def as_csv(rows):
    rows = list(rows)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    columns = (
        "name",
        "original",
        "decision",
        "client",
        "selected",
        "scene",
        "score",
        "bytes",
        "flags",
        "issues",
        "sha256",
    )
    if rows and "photo_id" in rows[0]:
        columns += ("photo_id", "output_name", "wedding_moment")
    writer.writerow(columns)

    def cell(value):
        if isinstance(value, list):
            value = "|".join(value)
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    for row in rows:
        writer.writerow([cell(row.get(k)) for k in columns])
    return stream.getvalue()


def publish(path, content):
    """Publish only a complete report. Never replace an existing name."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            stream.write(content.encode("utf-8"))
            stream.close()
            os.link(pending, path)
        finally:
            pending.unlink(missing_ok=True)


def deliver(report, paths, destination, *, before_publish=None):
    if report["blockers"]:
        raise ValueError("Delivery blocked")
    destination.mkdir()
    created = []
    try:
        with tempfile.TemporaryDirectory(dir=destination) as tmp:
            staged = Path(tmp)
            for row in report["rows"]:
                if not row["selected"]:
                    continue
                name = check_name(row.get("output_name", row["name"]))
                source = paths[row["name"]]
                if (
                    source.name != Path(row["name"]).name
                    or source.is_symlink()
                    or not source.is_file()
                ):
                    raise ValueError("Source does not match the delivery name")
                with source.open("rb") as src, (staged / name).open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                if digest(staged / name) != row.get("sha256"):
                    raise ValueError("Copy verification failed")
            if before_publish:
                before_publish()
            for child in staged.iterdir():
                target = destination / child.name
                os.link(child, target)
                created.append(target)
            if before_publish:
                before_publish()
    except BaseException:
        for target in created:
            target.unlink(missing_ok=True)
        if not any(destination.iterdir()):
            destination.rmdir()
        raise


def as_html(report):
    """Offline worklist. Untrusted names only enter text nodes."""
    data = json.dumps(report, ensure_ascii=True, allow_nan=False).replace("<", r"\u003c")
    return (
        """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<title>PixCull · 交付复核</title>
<style>
*{box-sizing:border-box}body{font:16px/1.6 system-ui;background:#161616;color:#eee;margin:4vw auto;width:min(94%,1100px)}
header,nav{display:flex;align-items:center;gap:1rem;flex-wrap:wrap}h1{font-size:1.5rem}
strong,#summary{color:#eaca98}button,input,select{font:inherit;padding:.55rem .85rem;border-radius:.5rem;
color:inherit;border:1px solid #777;background:#222;max-width:100%}button{background:#eaca98;color:#161616;cursor:pointer}
main{overflow:auto}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:.8em;border-bottom:1px solid #555}
th{color:#eaca98}td:first-child{overflow-wrap:anywhere;min-width:10em}small{color:#ccc}
#checks{display:grid;grid-template-columns:repeat(auto-fit,minmax(185px,1fr));gap:8px;margin-bottom:1rem}
#checks button{background:#242424;color:#eee;text-align:left;border:1px solid #515151;overflow-wrap:anywhere}
#checks button[aria-pressed=true]{outline:2px solid #eaca98}
#checks button[data-state=missing],#checks button[data-state=unmeasured]{color:#ffbc9a;border-color:#ad6640}
#checks button small{display:block;color:inherit}
#revision{font-size:1rem}#gaps:empty{display:none}
</style>
<header><strong>PixCull</strong><h1>交付复核</h1></header>
<p id="summary"></p><p id="gaps"></p>
<section id="commission" hidden><h2 id="revision"></h2><div id="checks"></div></section>
<nav><input type="search" id="search" aria-label="检索文件、场景和风险" placeholder="文件、场景、风险">
<select id="risk" aria-label="筛选风险"><option value="">所有风险</option></select>
<button id="save">导出当前清单</button><output id="count" aria-live="polite"></output></nav>
<small>导出的是复核清单，包含文件名。筛选只改变此页显示，交付范围由已批准的委托或复核命令指定。</small>
<main><table><thead><tr><th>文件</th><th>场景</th><th>原判 → 当前</th><th>客户</th><th>交付</th><th>复核原因</th></tr></thead>
<tbody id="list"></tbody></table></main>
<script>
const report = """
        + data
        + """;
const el = id => document.getElementById(id);
const verdict = {keep:'保留',maybe:'待定',cull:'淘汰'};
const labels = {client_conflict:'客户选择与判决不一致',unreviewed:'未人工判决',maybe:'待定',
rescued:'改为保留',rejected:'改为淘汰',changed:'改为待定',technical:'技术标记',borderline:'分界附近',
burst_empty:'连拍无保留',burst_multiple:'连拍多选',missing:'原片缺失',empty:'空文件',unreadable:'无法读取',
star_conflict:'星级不同',label_conflict:'颜色不同',name_collision:'文件重名',sidecar_collision:'侧车重名',
duplicate_content:'内容重复',decode_failed:'解码失败',empty_selection:'交付为空',over_budget:'超过体量上限',unknown_pick:'选片未匹配'};
Object.assign(labels, {source_mismatch:'原片路径或类型异常', required_missing:'指定照片未选入',
forbidden:'禁发照片或其副本', approval_stale:'选片已变动，需重新批准', commission_pending:'委托待确认',
unbound_decision:'人工记录未匹配'});
const moments = {total:'不同内容的照片',hair_combing:'上头',door_block:'堵门',tea_ceremony:'敬茶',kneeling_bow:'跪拜',ring_exchange:'交换戒指',first_kiss:'初吻'};
const states = {missing:'缺失',unmeasured:'未测',fulfilled:'达标',waived:'已豁免'};
const momentName = k => Object.hasOwn(moments,k) ? moments[k] : k;
const label = k => {
 const [state,id] = k.split(':');
 return id && states[state] ? momentName(id)+' · '+states[state] : labels[k] || k;
};
el('summary').textContent = '全场交付范围 · '+({keep:'保留',client:'客户选择',union:'保留与客户选择并集'})[report.scope]+' '+report.selected+' 张 · '+report.total_bytes+' 字节 · '+
(report.blockers.length ? '阻断原因 '+report.blockers.map(label).join('、') : '本次检查未发现阻断');
el('gaps').textContent = [
 report.missing_picks.length ? '未匹配客户选择 '+report.missing_picks.join('、') : '',
 report.orphan_reviews.length ? '未匹配人工记录 '+report.orphan_reviews.join('、') : ''
].filter(Boolean).join(' · ');
for (const k of Object.keys(report.counts)) el('risk').add(new Option(label(k),k));
let current, focusMoment;
if(report.commission){
 const c = report.commission;
 el('commission').hidden = false;
 el('revision').textContent='委托第 '+c.revision+' 版 · '+c.actor+' 批准 · 点击查看对应照片，再次点击恢复';
 for(const check of c.checks){
  const b=document.createElement('button'), note=document.createElement('small');
  b.dataset.state=check.status;
  b.textContent=momentName(check.id)+' · '+states[check.status];
  note.textContent=check.count+' / '+check.minimum+' 张'+(check.waiver?' · '+check.waiver:'')+
    (check.confirmed?.length?' · 人工确认 '+check.confirmed.length+' 张':'');
  b.append(note);
  b.setAttribute('aria-pressed','false');
  b.onclick=()=>{
   focusMoment=focusMoment===check.id?null:check.id;
   for(const other of el('checks').children) other.setAttribute('aria-pressed','false');
   b.setAttribute('aria-pressed',String(!!focusMoment));
   render();
  };
  el('checks').append(b);
 }
}
function render(){
 const needle=el('search').value.toLowerCase(), risk=el('risk').value;
 current=report.rows.filter(r=>(!focusMoment||(focusMoment==='total'?r.selected:
 (r.confirmed_moment||r.wedding_moment)===focusMoment))&&(!risk||r.issues.includes(risk))&&
 [r.name,r.scene,r.photo_id||'',r.wedding_moment||'',momentName(r.confirmed_moment||r.wedding_moment||''),...r.flags,...r.issues,...r.issues.map(label)].join(' ').toLowerCase().includes(needle));
 el('count').textContent='当前显示 '+current.length+' / '+report.rows.length;
 const frag=document.createDocumentFragment();
 for(const r of current){
  const tr=document.createElement('tr');
  const moment=r.confirmed_moment||r.wedding_moment;
  const scene = r.scene + (moment?' · '+momentName(moment)+(r.confirmed_moment?'（已确认）':''):'');
  for(const v of [r.name,scene,verdict[r.original]+' → '+verdict[r.decision],r.client?'✓':'—',r.selected?'✓':'—',
    [...r.issues.map(label),...r.flags].join('、')]){
   const td=document.createElement('td');td.textContent=v;tr.append(td);
  }
  frag.append(tr);
 }
 el('list').replaceChildren(frag);
}
el('search').oninput=el('risk').onchange=render;
el('save').onclick=()=>{
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([JSON.stringify(current,null,2)],{type:'application/json'}));
 a.download='review-selection.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
};
render();
</script></html>"""
    )
