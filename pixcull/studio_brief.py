"""Human-confirmed briefs, evidence-based recall and bounded set selection."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import UTC, datetime

SPAN = re.compile(
    r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)\s*[-–—~至到]\s*([01]?\d|2[0-3]):([0-5]\d)(?!\d)"
)
POINT = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)(?=\s|$)")
LIST_MARK = re.compile(r"^(?:(?:[-*•]\s+|\d{1,3}(?:[.)]\s+|、\s*)))?(?:\[[ xX]\]\s*)?")
QUANTITY = re.compile(
    r"(?<![-.\d])(?:至少\s*|at least\s+)?([1-9]\d{0,3})\s*(?:张|枚|photos?\b|frames?\b)", re.I
)
RESTRICT = (
    r"禁[发發]|(?:[严嚴]禁|禁止|不要|[请請]勿|不得|不可|不)"
    r"(?:交付|外[发發]|[发發][布佈]|公[开開]|分享|上[传傳])"
)
ENGLISH_BAN = r"(?:please\s+)?(?:do\s+not|don['’]t)\s+(?:deliver|share|publish|post|upload)\b"
BAN = re.compile(
    rf"^(?:{RESTRICT}|不要|排除|除外|exclude\b|{ENGLISH_BAN}|forbid\b)", re.I
)
TRAILING_BAN = re.compile(rf"(?:{RESTRICT}|は?(?:非公開|(?:公開|掲載|投稿)(?:禁止|不可)))$")
INCLUDE = re.compile(r"^(?:必须|必交|必选|必拍|至少|需要|include\b|require\b|必須)", re.I)
OPTIONAL = re.compile(r"^(?:备选|可选|想拍|希望拍到|optional\b)", re.I)
# A leading 不要 reverses the meaning of 忘记/漏拍. Never classify it as a ban.
OMISSION = re.compile(r"^(?:(?:再|千万|務必|务必|一定)\s*)?(?:忘|漏|忽略|省略|跳[过過]|[错錯][过過]|放[弃棄])")
# Conditional release is not an instruction to deliver, or a blanket ban.
# Require a separate, explicit decision before even fully linked rows can pass.
CONSENT = re.compile(
    r"(?:不|未|无|無|须|須|需|待)(?:[经經获獲得]取?|取得)?(?:肖像[权權]?|家[长長]|本人|[监監][护護]人)?"
    r"(?:授[权權]|同意|[确確][认認]|[许許]可|[审審]批)|"
    r"(?:授[权權]|同意|[确確][认認]|[许許]可|[审審]批)(?:[以之通]?[后後过過]|方可|才[能可])|"
    r"[仅僅]在|只(?:交|[发發给給]|供|限)|"
    r"(?:許可|承諾|同意|承認)(?:が[出下必]|を[得取]|待ち|後|次第)|要確認|顔出し\s*(?:NG|不可|禁止)|"
    r"\b(?:subject\s+to|pending|after|once|upon|requires?|declined|awaiting)\s+"
    r"(?:(?:a|the|prior|written|parental|client|guardian|explicit|final)\s+){0,3}"
    r"(?:consent|permission|approval|approved|authori[sz](?:ation|ed)|sign[- ]?off|review|release)\b",
    re.I,
)
UNCERTAIN = re.compile(
    r"不[要含外对對予准许允傳传晒曬登放刊交给給留拍选選发發送得可愿願]|不同意|未同意|"
    r"不(?:分享|上传|公开|展示|提供|需要|建议|希望|漏)|错过|避免|漏拍|取消|"
    r"除了|除外|排除|但|或者|除非|如果|[仅僅][限作供可能]|勿[传傳发發用拍交]|"
    r"[暂暫]不|限(?:个人|本人|家属|亲友)|[须需須][经經]|内部|內部|"
    r"未[经經获獲]|[尚仍]未|[未无無]授[权權]|禁[止用传傳拍交發发]|[谢謝拒][绝絕]|"
    r"(?:撮影|納品|掲載|共有|投稿|公開|使用|配布|転載)(?:は|を|が)?(?:なし|不可|禁止|厳禁|お断り|しな|しません|しないで|NG)|"
    r"非[公掲]|[許承]諾が必要|許可なく|外部秘|社外秘|[要未]許可|同意なし|[許承]諾なし|"
    r"\b(?:off[- ]limits|private|restricted|withhold|redact|embargo(?:ed)?|avoid|omit|skip|"
    r"only\s+(?:if|after|for|with)|(?:pending|requires?)\s+(?:approval|consent)|"
    r"(?:must|should|can|may|shall|will)\s+not|isn['’]t|aren['’]t)\b|"
    r"不能|保密|仅供|均可|不准|(?:^|\s)勿|勿发|免拍|无需|"
    r"必须|必交|必选|备选|可选|(?:上午|下午|晚上|凌晨)\s*\d|"
    r"[严嚴]禁|非公[开開]|[仅僅]供|[限僅仅]內部|[限僅仅]内部|"
    r"漏掉|漏了|[请請]勿|不希望|不建[议議]|[暂暫][缓緩]|未[经經]|仅限|僅限|"
    r"\b(?:confidential|(?:internal|private)\s+use\s+only|keep\b.*\bprivate)\b|"
    r"(?:\band\b|&|,)\s*(?:please\s+)?(?:include|require|deliver|publish|post|share|upload)\b|"
    r"\b(?:unless|not|never|except|without|or|no|exclude|optional|am|pm|but|if|cannot|"
    r"(?:don|doesn|won|can|shouldn|mustn)['’]t)\b",
    re.I,
)
RANGE = re.compile(
    r"至多|最多|不超过|不多于|不少于|限\s*\d|≤|≥|[<>]|"
    r"\d\s*[-–—~至到或/]\s*\d+\s*(?:张|枚|photos?|frames?)|"
    r"(?:[约約近超每各]|大概|不低于|不少於)\s*\d+\s*(?:张|枚)|"
    r"\d+\s*(?:张|枚)\s*(?:以内|以下|左右|为限|以內|まで)|"
    r"\b(?:at most|no more than|up to|exactly|around|approximately|about|between)\s+\d+|"
    r"\b\d+\s+(?:or|to|through)\s+\d+\s+(?:photos?|frames?)\b",
    re.I,
)


def _plain(line):
    """Extract a conservative draft. All uncertain conditions must be edited before confirmation."""
    s = LIST_MARK.sub("", unicodedata.normalize("NFKC", line).strip(), count=1)
    times = SPAN.findall(s)
    window = None
    if times:
        a, b, c, d = map(int, times[0])
        window = [a * 60 + b, c * 60 + d]
        s = SPAN.sub(" ", s).strip()
    elif point := POINT.match(s):
        h, m = map(int, point.groups())
        window = [h * 60 + m] * 2
        s = s[point.end() :].strip()
    s = s.strip(" :,。\t")
    quantities = QUANTITY.findall(s)
    head = BAN.match(s)
    tail = TRAILING_BAN.search(s)
    forbidden = bool(head or tail)
    optional = bool(OPTIONAL.match(s))
    if head:
        body = s[head.end() :]
    elif tail:
        body = s[: tail.start()]
    elif optional:
        body = OPTIONAL.sub("", s)
    else:
        body = INCLUDE.sub("", s)
    label = QUANTITY.sub("", body).strip(" :,。\t")
    issue = ""
    if any(unicodedata.category(ch) in ("Cf", "Zl", "Zp") for ch in line):
        issue = "原文含不可见的方向、间隔或换行符。请重新输入这一行，再核对禁发和数量。"
    elif not label:
        issue = "请补充要拍摄或禁发的对象。"
    elif (
        len(times) > 1
        or (times and window[0] == window[1])
        or re.search(r"\d+:\d+|\b(?:am|pm)\b", label, re.I)
        or (window and re.match(r"[-–—~]|[至到](?:\s|\d)", label))
    ):
        issue = "每行只写一个 24 小时制时刻或时间段，如 09:30–10:15。"
    elif (
        len(quantities) > 1
        or RANGE.search(s)
        or re.search(
            r"(?:\d|[零一二三四五六七八九十百千万两兩几数多])\s*(?:张|枚|photos?\b|frames?\b)|"
            r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|a few|several)\s+(?:photos?|frames?)\b",
            label,
            re.I,
        )
    ):
        issue = "请用阿拉伯数字写一个最低张数，如 2 张。"
    elif (forbidden or optional) and quantities:
        issue = "禁发或备选项不设最低数量。请去掉张数，或另写必交项。"
    elif head and head.group() == "不要" and OMISSION.match(label):
        issue = "这行可能是在提醒必拍。请将“不要忘记”等说法改成“必交”或“禁发”，再核对原文。"
    elif CONSENT.search(label):
        issue = "请先核实授权条件或指定接收人。确认后单独写明必交或禁发，未确认时请保留待澄清。"
    elif (
        UNCERTAIN.search(label)
        or (optional and forbidden)
        or (head and tail and head.span() != tail.span())
    ):
        issue = "这行可能含有例外、否定或多种要求。请分行写明必交、备选或禁发，再核对原文。"
    result = {
        "raw": line,
        "label": label,
        "minimum": 0 if forbidden or optional else int(quantities[0]) if quantities else 1,
        "forbidden": forbidden,
        "window": window,
        "unclear": bool(issue),
    }
    if issue:
        result["issue"] = issue
    if optional:
        result.update(optional=True, state="备选")
    return result


def parse(text):
    if (
        not isinstance(text, str)
        or len(text) > 16000
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text)
    ):
        raise ValueError("清单仅支持 16000 字以内的纯文本")
    from pixcull import studio_shots

    rows = []
    source = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    for number, line in enumerate(source.split("\n"), 1):
        raw = line.strip()
        if not raw:
            continue
        if len(line) > 240 or len(rows) >= 80:
            raise ValueError(f"第 {number} 行超出限制，每项最多 240 字，每份清单最多 80 项")
        try:
            rule = studio_shots.line(raw) if raw.startswith(studio_shots.PREFIX) else _plain(line)
        except ValueError as err:
            raise ValueError(f"第 {number} 行，{err}") from err
        rows.append({**rule, "sourceLine": number})
    if not rows:
        raise ValueError("请填写至少一项要求")
    return rows


def _terms(rule):
    label = unicodedata.normalize("NFKC", rule["label"]).casefold()
    # A group-photo suffix describes the pose, not part of the second subject's name.
    sep = r"[\s、+&与和,·/]+"
    if re.search(sep, label.strip()):
        label = re.sub(r"(?:合影|合照|同框)$", "", label)
    return list(dict.fromkeys(t for t in re.split(sep, label) if t and t not in {"—", "-", "and"}))


def _minute(row):
    # EXIF wall time is stored relative to a naive epoch; never shift it to the host timezone.
    for signature in ((row.get("metrics") or {}).get("signature"), row.get("signature")):
        if not isinstance(signature, dict):
            continue
        stamp = signature.get("at")
        if type(stamp) not in (int, float):
            continue
        try:
            dt = datetime.fromtimestamp(stamp, UTC)
        except (ValueError, OSError, OverflowError):
            continue
        return dt.hour * 60 + dt.minute
    return None


def _inside(window, minute):
    if window is None or minute is None:
        return None
    a, b = window
    return a <= minute <= b if a <= b else minute >= a or minute <= b


def _term_pattern(token):
    # A camera suffix (Ann02) and an underscore are common separators, but
    # "Ann" inside "Joanna" is not evidence that a second subject is present.
    letter = r"[a-z\u00c0-\u024f]"

    def edge(char):
        if char.isdigit():
            return r"\d"
        return letter if re.fullmatch(letter, char) else ""

    left, right = edge(token[0]), edge(token[-1])
    return re.compile(
        (f"(?<!{left})" if left else "") + re.escape(token) + (f"(?!{right})" if right else "")
    )


def recall(rows, rule):
    """Never gate a lead on a scene classifier or a quality threshold."""
    tokens = _terms(rule)
    patterns = [(token, _term_pattern(token)) for token in tokens]
    hits = []
    for i, row in enumerate(rows):
        name = unicodedata.normalize(
            "NFKC", " ".join(str(row.get(k) or "") for k in ("name", "label", "tag", "original"))
        ).casefold()
        matching = [t for t, pattern in patterns if t in name and pattern.search(name)]
        when = _inside(rule["window"], _minute(row)) if rule["window"] else None
        if matching or when:
            hits.append(
                {
                    "i": i,
                    "text": matching,
                    "time": when,
                    "allTerms": bool(tokens and len(matching) == len(tokens)),
                }
            )
    hits.sort(key=lambda x: (not x["allTerms"], -len(x["text"]), x["time"] is not True, x["i"]))
    return hits


def suggest(rows, rules, current, links=None):
    """Combine text, clock and single-subject draft links without asserting an identity."""
    if type(current) is not int or not 0 <= current < len(rules):
        raise ValueError("条目不存在")
    rule = rules[current]
    terms = _terms(rule)
    by_id = {hit["i"]: hit for hit in recall(rows, rule)}
    linked = {}
    if links is not None:
        if not isinstance(links, list) or len(links) != len(rules):
            raise ValueError("清单已改变，请重新关联")
        for i, (source, indices) in enumerate(zip(rules, links, strict=True)):
            if not isinstance(indices, list) or any(
                type(k) is not int or not 0 <= k < len(rows) for k in indices
            ):
                raise ValueError("清单关联超出项目")
            if (
                i == current
                or len(terms) < 2
                or source["forbidden"]
                or source["unclear"]
                or source.get("kind")
            ):
                continue
            names = _terms(source)
            if len(names) != 1 or names[0] not in terms:
                continue
            for k in indices:
                linked.setdefault(k, set()).add(names[0])
                by_id.setdefault(k, {"i": k, "text": []})
    for i, hit in by_id.items():
        minute = _minute(rows[i])
        hit["clock"] = None if minute is None else f"{minute // 60:02d}:{minute % 60:02d}"
        hit["time"] = _inside(rule["window"], minute)
        hit["linked"] = [t for t in terms if t in linked.get(i, ())]
        hit["matched"] = len(set(hit["text"]) | set(hit["linked"]))
        hit["allTerms"] = bool(terms) and hit["matched"] == len(terms)
    hits = sorted(
        by_id.values(),
        key=lambda h: (
            not h["allTerms"],
            -h["matched"],
            h["time"] is not True,
            h["time"] is False,
            h["i"],
        ),
    )
    return {"terms": terms, "hits": hits}


def validate(request, total):
    items = parse(request["text"])
    links = request["links"]
    if not isinstance(links, list) or len(links) != len(items):
        raise ValueError("清单已改变，请重新关联")
    for rule, indices in zip(items, links, strict=True):
        if rule["unclear"]:
            raise ValueError(f"第 {rule['sourceLine']} 行有歧义。{rule['issue']}")
        if not isinstance(indices, list) or any(
            type(i) is not int or not 0 <= i < total for i in indices
        ):
            raise ValueError("清单关联超出项目")
        rule["indices"] = list(dict.fromkeys(indices))
        if not indices and not rule.get("optional"):
            raise ValueError("请为每项确认关联照片，包括禁发项")
    pins = request.get("pins", [[] for _ in items])
    if not isinstance(pins, list) or len(pins) != len(items):
        raise ValueError("请核对每一行指定的照片")
    claimed = set()
    for r, ids in zip(items, pins, strict=True):
        if (
            not isinstance(ids, list)
            or any(type(i) is not int for i in ids)
            or len(ids) > r["minimum"]
            or len(set(ids)) != len(ids)
            or not set(ids).issubset(r["indices"])
        ):
            raise ValueError(f"第 {r['sourceLine']} 行只能指定已关联的照片，不能超过必交张数")
        if not claimed.isdisjoint(ids):
            raise ConflictError(
                "pin",
                "同一张照片不能指定给两个必交项",
                [
                    item["sourceLine"]
                    for item, other in zip(items, pins, strict=True)
                    if isinstance(other, list) and any(i in other for i in ids)
                ],
                claimed.intersection(ids),
            )
        claimed.update(ids)
        if ids:
            r["pins"] = sorted(ids)
    n = request["limit"]
    if type(n) is not int or not 1 <= n <= total:
        raise ValueError("目标数量需要在项目张数以内")
    decisions = {}
    for key in ("confirmed", "cancelled"):
        ids = request.get(key, [])
        if not isinstance(ids, list) or any(type(i) is not int or not 0 <= i < total for i in ids):
            raise ValueError("客户确认或取消记录超出项目")
        decisions[key] = sorted(set(ids))
    if set(decisions["confirmed"]) & set(decisions["cancelled"]):
        raise ValueError("同一张照片同时被客户确认和取消")
    return {"items": items, "limit": n, **decisions}


def banned(brief):
    return {i for item in brief["items"] if item["forbidden"] for i in item["indices"]}


class ConflictError(ValueError):
    """A draft the photographer can correct, never a partially approved selection."""

    def __init__(self, code, message, lines=(), photos=()):
        super().__init__(message)
        self.details = {
            "code": code,
            "lines": sorted(set(lines)),
            "photos": sorted(set(photos))[:12],
        }

    def draft(self):
        return {"ready": False, "indices": [], "reason": str(self), "conflict": self.details}


def _explain_shortage(needed, eligible, locked, limit):
    """On infeasibility find the deficient subset, including slots consumed by outside locks.

    Source -> requirement -> unique frame -> either the sink (locked)
    or the remaining free-slot budget. A residual cut gives actionable lines.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import breadth_first_order, maximum_flow

    owner = {i: r["sourceLine"] for r in needed for i in r.get("pins", [])}
    total = sum(r["minimum"] for r in needed) - len(owner)
    frame_offset = len(needed) + 1
    frames = {
        k: frame_offset + j for j, k in enumerate(sorted(set().union(*eligible) - owner.keys()))
    }
    free = frame_offset + len(frames)
    end = free + 1
    edges = [(free, end, limit - len(locked))]
    for index, (r, options) in enumerate(zip(needed, eligible, strict=True), 1):
        edges.append((0, index, r["minimum"] - len(r.get("pins", []))))
        edges.extend((index, frames[i], total + 1) for i in options if i in frames)
    edges.extend((node, end if k in locked else free, 1) for k, node in frames.items())
    a, b, v = zip(*edges, strict=True)
    graph = coo_matrix((v, (a, b)), shape=(end + 1, end + 1), dtype="int32").tocsr()
    flow = maximum_flow(graph, 0, end)
    gap = total - int(flow.flow_value)
    if gap <= 0:
        return ConflictError("solver", "暂时无法生成整组，请保留草稿并重新预览。")
    residual = graph - flow.flow
    residual.eliminate_zeros()
    reached = set(breadth_first_order(residual, 0, directed=True, return_predecessors=False))
    affected = [i for i in range(len(needed)) if i + 1 in reached]
    lines = {needed[i]["sourceLine"] for i in affected}
    photos = set().union(*(eligible[i] for i in affected))
    lines.update(owner[i] for i in photos if i in owner)
    if free in reached:
        return ConflictError(
            "capacity",
            f"已锁定 {len(locked)} 张，剩余名额还缺 {gap} 张。请检查锁片或提高目标。",
            lines,
            locked,
        )
    return ConflictError(
        "overlap",
        f"交付项重叠，尚缺 {gap} 张独立照片。每张只能抵扣一项，请补充不同的关联或复核指定照片。",
        lines,
        photos,
    )


def solve(view, brief, force=None, timeout=2.0):
    """One distinct witness per slot. Repeated composition is a soft cost."""
    rows = view["rows"]
    n = len(rows)
    limit = brief["limit"]
    locked = {i for i, r in enumerate(rows) if r.get("manual") == "keep"}
    locked.update(brief.get("confirmed", []))
    pinned = {i for r in brief["items"] for i in r.get("pins", [])}
    locked.update(pinned)
    forbidden = banned(brief) | set(brief.get("cancelled", []))
    ineligible = (
        forbidden
        | set(view.get("missing", []))
        | {
            i
            for i, r in enumerate(rows)
            if r.get("manual") == "cull" or (r.get("metrics") or {}).get("error")
        }
    )
    if locked & ineligible:
        bad = locked & ineligible
        lines = [r["sourceLine"] for r in brief["items"] if bad.intersection(r["indices"])]
        raise ConflictError(
            "blocked", "锁片同时属于禁发、淘汰、缺失或不可读项，请先复核。", lines, bad
        )
    if len(locked) > limit:
        raise ConflictError(
            "locks",
            f"已锁定 {len(locked)} 张，超过目标 {limit} 张。请检查必交项、锁片或目标张数。",
            photos=locked,
        )
    if n - len(ineligible) < limit:
        raise ConflictError(
            "availability",
            f"排除禁发、淘汰、缺失和不可读照片后，尚缺 {limit - (n - len(ineligible))} 张。",
            photos=ineligible,
        )
    if force is not None and (
        len(force) != limit or force & ineligible or not locked.issubset(force)
    ):
        raise ValueError("替换违反锁片、禁发或总量要求")
    needed = [r for r in brief["items"] if not r["forbidden"] and not r.get("optional")]
    if sum(r["minimum"] for r in needed) > limit:
        raise ConflictError(
            "quota",
            f"各项独立交付数量之和超过上限，至少需要 {sum(r['minimum'] for r in needed)} 张。",
            [r["sourceLine"] for r in needed],
        )
    costs = [
        -round(float(r.get("score") or 0) * 1_000_000) + i / (max(1, n) * limit)
        for i, r in enumerate(rows)
    ]
    # With one delivery slot no composition can repeat. The lowest cost
    # eligible candidate is the exact optimum, including the stable tie break.
    if limit == 1:
        must = force if force is not None else locked
        options = (set(needed[0]["indices"]) if needed else set(range(n))) - ineligible
        if force is not None:
            options &= force
        if not options:
            rule = needed[0]
            raise ConflictError(
                "shortage",
                f"「{rule['label']}」尚缺 1 张可用照片",
                [rule["sourceLine"]],
                rule["indices"],
            )
        if must and not must.issubset(options):
            raise ConflictError(
                "capacity", "锁片未关联唯一的必交项，请检查锁片或提高目标。",
                [needed[0]["sourceLine"]], must,
            )
        picked = [min(must or options, key=costs.__getitem__)]
        return _checked_solution(
            view, picked, [picked.copy()] if needed else [], limit,
            needed, must, ineligible, pinned, forbidden,
        )

    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import coo_matrix

    coords = []
    low = []
    high = []

    def add(entries, lo, hi):
        for i, v in entries:
            coords.append((len(low), i, v))
        low.append(lo)
        high.append(hi)

    add(((i, 1) for i in range(n)), limit, limit)
    witness = {}
    edges = []
    eligible = []
    fixed = []
    for j, r in enumerate(needed):
        candidates = set(r["indices"]) - ineligible
        if force is not None:
            candidates &= force
        if len(candidates) < r["minimum"]:
            raise ConflictError(
                "shortage",
                f"「{r['label']}」尚缺 {r['minimum'] - len(candidates)} 张可用照片",
                [r["sourceLine"]],
                set(r["indices"]) - candidates,
            )
        eligible.append(candidates)
        variables = []
        for i in sorted(candidates):
            k = len(costs)
            costs.append(0)
            variables.append((k, 1))
            witness.setdefault(i, []).append((k, 1))
            edges.append((k, i, j))
            if i in pinned and i in r.get("pins", []):
                fixed.append(k)
        add(variables, r["minimum"], r["minimum"])
    for i, vs in witness.items():
        add([*vs, (i, -1)], -np.inf, 0)
    for group in view.get("groups", []):
        k = len(costs)
        # Charge only repeated compositions. A singleton outside every group
        # must not be disadvantaged by a reward for entering a duplicate group.
        penalty = 80000 if group["kind"] != "duplicate" else 250000
        for i in group["indices"]:
            costs[i] += penalty
        costs.append(-penalty)
        add([(k, 1), *((i, -1) for i in group["indices"])], -np.inf, 0)
    width = len(costs)
    lb = np.zeros(width)
    ub = np.ones(width)
    if force is not None:
        locked = force
    lb[fixed] = 1
    lb[list(locked)] = 1
    ub[list(ineligible)] = 0
    # Only optional, ungrouped fillers are interchangeable. At most this many
    # can fit alongside all locks and the distinct witnesses still required.
    slots = (
        limit
        - len(locked)
        - max(0, sum(r["minimum"] for r in needed) - len(locked.intersection(witness)))
    )
    constrained = set(witness) | locked | ineligible
    for group in view.get("groups", []):
        constrained.update(group["indices"])
    fillers = [i for i in range(n) if i not in constrained]
    if len(fillers) > max(0, slots):
        fillers.sort(key=costs.__getitem__)
        ub[fillers[max(0, slots) :]] = 0
    ri, ci, data = zip(*coords, strict=True)
    matrix = coo_matrix((data, (ri, ci)), shape=(len(low), width)).tocsc()
    answer = milp(
        costs,
        integrality=np.ones(width),
        bounds=Bounds(lb, ub),
        constraints=LinearConstraint(matrix, low, high),
        options={"time_limit": timeout, "mip_rel_gap": 0.0, "presolve": True},
    )
    if answer.status == 1:
        return ConflictError("timeout", "求解超时。关联已保留为草稿，未生成可批准方案。").draft()
    if not answer.success:
        if answer.status == 2:
            raise _explain_shortage(needed, eligible, locked, limit)
        raise ConflictError("solver", "求解未完成，请保留草稿并重新预览。")
    picked = [i for i in range(n) if answer.x[i] > 0.5]
    used = [[] for _ in needed]
    for k, i, j in edges:
        if answer.x[k] > 0.5:
            used[j].append(i)
    return _checked_solution(
        view, picked, used, limit, needed, locked, ineligible, pinned, forbidden
    )


def _checked_solution(view, picked, used, limit, needed, locked, ineligible, pinned, forbidden):
    """Apply the same final delivery checks to direct and optimized selections."""
    actual = set(picked)
    assigned = [i for bucket in used for i in bucket]
    if (
        len(actual) != limit
        or not actual.issuperset(locked)
        or actual & ineligible
        or not actual.issuperset(assigned)
        or len(set(assigned)) != len(assigned)
        or any(
            len(ids) != r["minimum"]
            or not set(ids).issubset(r["indices"])
            or not set(r.get("pins", [])).issubset(ids)
            for ids, r in zip(used, needed, strict=True)
        )
    ):
        raise ValueError("独立复核失败，请勿交付")
    summary = {
        "required": len(assigned),
        "pinned": sorted(pinned),
        "tightLines": [
            r["sourceLine"]
            for r in needed
            if len(set(r["indices"]) - ineligible - (pinned - set(r.get("pins", []))))
            == r["minimum"]
        ],
        "repeatedGroups": sum(
            len(actual.intersection(g["indices"])) > 1 for g in view.get("groups", [])
        ),
    }
    return {
        "ready": True,
        "indices": picked,
        "coverage": used,
        "forbidden": sorted(forbidden),
        "summary": summary,
    }


def plan(view, req):
    brief = validate(req, len(view["rows"]))
    saved = view.get("brief")
    restored = bool(
        saved and saved.get("revision") == view["revision"] and saved.get("brief") == brief
    )
    base = set(saved["indices"]) if restored else None
    if base is not None and any(type(i) is not int or not 0 <= i < len(view["rows"]) for i in base):
        raise ValueError("历史选片超出本项目，请重新核对")
    result = solve(view, brief, base)
    if not result["ready"]:
        return result
    previous = result["indices"]
    swap = req.get("swap")
    if swap is not None:
        if (
            not isinstance(swap, list)
            or len(swap) != 2
            or any(type(i) is not int or not 0 <= i < len(view["rows"]) for i in swap)
            or swap[0] not in previous
            or swap[1] in previous
        ):
            raise ValueError("请选择一张入选照片和一张不同的备选")
        before = result
        result = solve(view, brief, (set(previous) - {swap[0]}) | {swap[1]})
        if not result["ready"]:
            return result
        required = [r for r in brief["items"] if r["minimum"]]
        a, b = (view["rows"][i].get("score") for i in swap)
        result["delta"] = {
            "lines": [
                r["sourceLine"]
                for r, prior, now in zip(
                    required, before["coverage"], result["coverage"], strict=True
                )
                if prior != now
            ],
            "score": None if a is None or b is None else round(b - a, 6),
            "repeatedGroups": result["summary"]["repeatedGroups"]
            - before["summary"]["repeatedGroups"],
        }
    result.update(brief=brief, previous=previous, swap=swap, restored=restored)
    payload = json.dumps([view["id"], view["revision"], result], sort_keys=True).encode()
    result["token"] = hashlib.sha256(payload).hexdigest()
    return result
