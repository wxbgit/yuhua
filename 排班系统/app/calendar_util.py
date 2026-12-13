"""年度日历：工作日 / 周末 / 法定节假日 / 调休上班日 / 连休区间

需求第 4.3 节：
- 法定节假日默认 13 天，可配置
- 内置调休日历，逐日标记四类日期
- 连休区间用于"连休最大化休息"
"""
from __future__ import annotations

import datetime as dt

WORKDAY = "workday"          # 普通工作日
WEEKEND = "weekend"          # 周六周日
HOLIDAY = "holiday"          # 法定节假日
ADJUSTED = "adjusted"        # 调休上班日（周六周日被调为工作日）

TYPE_NAME = {WORKDAY: "工作日", WEEKEND: "周末", HOLIDAY: "法定节假日", ADJUSTED: "调休上班日"}
WEEKDAY_NAME = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# 2027 年模拟法定节假日（13 天，按 2025 年起的新口径：除夕、5/2 纳入）
# 正式上线时应通过"节假日调休日历导入"覆盖
DEFAULT_HOLIDAYS_2027 = [
    ("2027-01-01", "元旦"),
    ("2027-02-05", "春节·除夕"),
    ("2027-02-06", "春节·初一"),
    ("2027-02-07", "春节·初二"),
    ("2027-02-08", "春节·初三"),
    ("2027-04-05", "清明节"),
    ("2027-05-01", "劳动节"),
    ("2027-05-02", "劳动节"),
    ("2027-06-09", "端午节"),
    ("2027-09-15", "中秋节"),
    ("2027-10-01", "国庆节"),
    ("2027-10-02", "国庆节"),
    ("2027-10-03", "国庆节"),
]


def daterange(start: dt.date, end: dt.date):
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def clean_holiday_name(name: str) -> str:
    """从“春节·除夕”这类名称里取出节日归组名。"""
    text = str(name or "").strip()
    if not text:
        return "未命名节日"
    for sep in ("·", "-", "_", " "):
        head = text.split(sep)[0].strip()
        if head:
            text = head
            break
    return text


def holiday_key_of(year: int, name: str) -> str:
    """节日归组键，如 2027 年的春节 → “2027春节”。"""
    return f"{int(year)}{clean_holiday_name(name)}"


def build_holiday_groups(year: int, holidays: dict[str, str],
                         holiday_meta: dict[str, dict] | None = None) -> dict[str, tuple]:
    """按节日归组并编号，返回 {日期: (节日键, 第几天, 该节日共几天)}。

    holiday_meta 可覆盖库中已存的分组（形如 {日期: {"key": ..., "seq": ...}}）。
    """
    meta = holiday_meta or {}
    groups: dict[str, list] = {}
    for day, name in sorted(holidays.items()):
        m = meta.get(day) or {}
        groups.setdefault(m.get("key") or holiday_key_of(year, name), []).append(day)
    out: dict[str, tuple] = {}
    for gkey, days in groups.items():
        days = sorted(days)
        for i, day in enumerate(days, start=1):
            m = meta.get(day) or {}
            seq = int(m.get("seq") or i)
            out[day] = (gkey, seq, len(days))
    return out


def build_year_calendar(year: int, holidays: dict[str, str] | None = None,
                        adjusted: set[str] | None = None,
                        holiday_meta: dict[str, dict] | None = None) -> dict[str, dict]:
    """生成某年度逐日类型。holidays: {日期: 名称}，adjusted: 调休上班日集合。"""
    if holidays is None:
        holidays = {}
        if year == 2027:
            holidays = dict(DEFAULT_HOLIDAYS_2027)
    adjusted = adjusted or set()
    groups = build_holiday_groups(year, holidays, holiday_meta)
    cal: dict[str, dict] = {}
    d = dt.date(year, 1, 1)
    while d.year == year:
        key = d.isoformat()
        is_weekend = d.weekday() >= 5
        if key in holidays:
            t = HOLIDAY
            note = holidays[key]
        elif key in adjusted:
            t = ADJUSTED
            note = "调休上班"
        elif is_weekend:
            t = WEEKEND
            note = ""
        else:
            t = WORKDAY
            note = ""
        gkey, gseq, gtotal = groups.get(key, ("", 0, 0))
        is_hol = t == HOLIDAY
        cal[key] = {"day": key, "type": t, "note": note,
                    "weekday": WEEKDAY_NAME[d.weekday()], "weekday_idx": d.weekday(),
                    "is_weekend_calendar": is_weekend,
                    "holiday_key": gkey if is_hol else "",
                    "holiday_seq": gseq if is_hol else 0,
                    "holiday_total": gtotal if is_hol else 0}
        d += dt.timedelta(days=1)

    # 标记连休区间（连续的非工作日块，长度 >= 3）
    keys = sorted(cal)
    i = 0
    streak_id = 0
    while i < len(keys):
        if cal[keys[i]]["type"] in (HOLIDAY, WEEKEND):
            j = i
            while j + 1 < len(keys) and cal[keys[j + 1]]["type"] in (HOLIDAY, WEEKEND):
                j += 1
            if j - i + 1 >= 3:
                streak_id += 1
                for k in range(i, j + 1):
                    cal[keys[k]]["streak"] = streak_id
                    cal[keys[k]]["streak_len"] = j - i + 1
            i = j + 1
        else:
            i += 1
    return cal


# ------------------------------------------------------ 星期规则（人员级 / 岗位级双层）
ALL_WEEKDAYS = frozenset(range(7))


def norm_work_weekdays(value) -> str:
    """归一化"可上班/可排班星期"为 7 位 0/1 串（周一→周日）。

    空串表示"不限制（全周）"；支持传入 7 位串或 weekday_idx 集合；
    其它非法输入按"不限制"处理，避免脏数据把人排到不该上的日子。
    """
    if isinstance(value, (list, tuple, set, frozenset)):
        picked = {int(x) for x in value if str(x).strip().lstrip("-").isdigit()}
        return "".join("1" if i in picked else "0" for i in range(7))
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) != 7 or any(c not in "01" for c in text):
        return ""
    return text


def weekdays_set(value) -> frozenset:
    """解析为星期集合；空串/非法返回全周。全 0 返回空集（表示每周都不排）。"""
    norm = norm_work_weekdays(value)
    if not norm:
        return ALL_WEEKDAYS
    return frozenset(i for i, c in enumerate(norm) if c == "1")


def work_weekdays_text(value) -> str:
    """人类可读文本，用于导出与提示。"""
    s = weekdays_set(value)
    if s == ALL_WEEKDAYS:
        return "全周"
    if not s:
        return "不排班"
    seq = [WEEKDAY_NAME[i] for i in sorted(s)]
    if seq == ["周一", "周二", "周三", "周四", "周五"]:
        return "周一至周五"
    if seq == ["周一", "周二", "周三", "周四", "周五", "周六"]:
        return "周一至周六"
    return "、".join(x.replace("周", "") for x in seq)


def works_on_day(day_info: dict, wd_value, holiday_off: bool = False) -> bool:
    """人员维度：此人今天是否可上班（周末规则 + 节假日规则）。"""
    t = day_info["type"]
    if t == ADJUSTED:
        return True                                  # 调休上班日按工作日处理
    if t == HOLIDAY:
        return not holiday_off                       # 法定节假日默认休息
    return day_info["weekday_idx"] in weekdays_set(wd_value)


def post_opens_on(day_info: dict, wd_value, holiday_off: bool = False) -> bool:
    """岗位维度：该岗位今天是否设岗（调休上班日按工作日处理，节假日按开关）。"""
    t = day_info["type"]
    if t == ADJUSTED:
        return True
    if t == HOLIDAY:
        return not holiday_off
    return day_info["weekday_idx"] in weekdays_set(wd_value)


def count_workable_days(day_infos: list[dict], wd_value, holiday_off: bool = False) -> int:
    return sum(1 for i in day_infos if works_on_day(i, wd_value, holiday_off))


# ------------------------------------------- 节假日岗位规则（节日第 N 天 / 具体日期）
SCOPE_SEQ = "seq"
SCOPE_DATE = "date"


def format_day_scope(kind: str, start, end=None) -> str:
    """生成规则粒度字符串：seq:4-7 / seq:3 / date:2027-10-04 / date:2027-10-04~2027-10-07。"""
    kind = SCOPE_DATE if str(kind).strip().lower().startswith("date") else SCOPE_SEQ
    a = str(start or "").strip()
    b = str(end or a).strip()
    if kind == SCOPE_SEQ:
        try:
            a = str(int(a))
            b = str(int(b or a))
        except (TypeError, ValueError):
            return ""
        return f"seq:{a}" if a == b else f"seq:{a}-{b}"
    if not a:
        return ""
    return f"date:{a}" if a == (b or a) else f"date:{a}~{b}"


def parse_day_scope(scope) -> dict | None:
    """解析规则粒度，返回 {kind, start, end}；无法解析返回 None。"""
    text = str(scope or "").strip()
    if not text:
        return None
    low = text.lower()
    if low.startswith(SCOPE_SEQ):
        body = text.split(":", 1)[1].strip() if ":" in text else ""
        if not body:
            return None
        lo, _, hi = body.partition("-")
        try:
            start = int(lo.strip())
            end = int(hi.strip() or start)
        except ValueError:
            return None
        if start < 1 or end < start:
            return None
        return {"kind": SCOPE_SEQ, "start": start, "end": end}
    if low.startswith(SCOPE_DATE):
        body = text.split(":", 1)[1].strip() if ":" in text else ""
        if not body:
            return None
        lo, _, hi = body.partition("~")
        start = _norm_day(lo)
        end = _norm_day(hi) if hi.strip() else start
        if not start or not end or end < start:
            return None
        return {"kind": SCOPE_DATE, "start": start, "end": end}
    return None


def _norm_day(text) -> str:
    """把 2027-10-4 / 2027/10/04 / 20271004 统一成 2027-10-04。"""
    raw = str(text or "").strip().replace("/", "-").replace(".", "-")
    if not raw:
        return ""
    parts = raw.split("-")
    try:
        if len(parts) == 1 and len(parts[0]) == 8 and parts[0].isdigit():
            return dt.date(int(parts[0][:4]), int(parts[0][4:6]), int(parts[0][6:])).isoformat()
        if len(parts) == 3:
            return dt.date(int(parts[0]), int(parts[1]), int(parts[2])).isoformat()
    except ValueError:
        return ""
    return ""


def day_scope_text(scope) -> str:
    """规则粒度的可读文本，用于界面与导出。"""
    parsed = parse_day_scope(scope)
    if not parsed:
        return str(scope or "")
    if parsed["kind"] == SCOPE_SEQ:
        if parsed["start"] == parsed["end"]:
            return f"节日第{parsed['start']}天"
        return f"节日第{parsed['start']}-{parsed['end']}天"
    if parsed["start"] == parsed["end"]:
        return parsed["start"]
    return f"{parsed['start']} 至 {parsed['end']}"


def rule_matches(day_info: dict, rule: dict) -> bool:
    """判断规则是否命中某一天。"""
    if not day_info or not rule or day_info.get("type") != HOLIDAY:
        return False
    scope = parse_day_scope(rule.get("day_scope"))
    if not scope:
        return False
    day = day_info.get("day") or ""
    rk = str(rule.get("holiday_key") or "")
    if rk and rk != (day_info.get("holiday_key") or ""):
        return False
    try:
        ry = int(rule.get("year") or 0)
    except (TypeError, ValueError):
        ry = 0
    if ry and day[:4].isdigit() and int(day[:4]) != ry:
        return False
    if scope["kind"] == SCOPE_SEQ:
        seq = int(day_info.get("holiday_seq") or 0)
        if seq <= 0:
            return False
        return scope["start"] <= seq <= scope["end"]
    return scope["start"] <= day <= scope["end"]


def holiday_rule_index(rules) -> dict[str, list]:
    """把规则列表按节日键归桶，holiday_key 为空的规则放到 '*' 桶（对所有节日生效）。"""
    index: dict[str, list] = {}
    for r in rules or []:
        key = str(r.get("holiday_key") or "").strip() or "*"
        index.setdefault(key, []).append(r)
    return index


def holiday_rule_posts(rule_index: dict, day_info: dict):
    """返回 (受规则管辖的模块集合, {(模块, 岗位): 人数})。

    第二项为 None 表示当日无任何规则生效；空 dict 表示有规则但全为“不开放”。
    """
    if not rule_index or not day_info or day_info.get("type") != HOLIDAY:
        return set(), None
    key = day_info.get("holiday_key") or ""
    rules = list(rule_index.get(key) or [])
    if key:
        rules += list(rule_index.get("*") or [])
    mods: set = set()
    posts: dict = {}
    hit = False
    for r in rules:
        if not rule_matches(day_info, r):
            continue
        hit = True
        mod = str(r.get("module") or "")
        mods.add(mod)
        if not int(r.get("open", 1) or 0):
            continue
        code = str(r.get("post_code") or "")
        try:
            cnt = int(r.get("staff_count") or 1)
        except (TypeError, ValueError):
            cnt = 1
        posts[(mod, code)] = max(1, cnt)
    if not hit:
        return set(), None
    return mods, posts


def is_open_day(day_info: dict, module: str, params: dict) -> bool:
    """判断某模块在某日是否开放（不含活动按钮判断）。"""
    t = day_info["type"]
    if module == "JZ":
        return True                                     # 24 小时
    if module == "MZ":
        if t == HOLIDAY:
            return bool(params.get("outpatient_holiday_open", False))
        if t == WEEKEND:
            return day_info["weekday_idx"] == 5          # 门诊周一至周六开放，周日休息
        return True
    if module == "ZY":
        return True                                     # 每天开放，周末/节假日减岗
    if module in ("SZ", "KF"):
        return t in (WORKDAY, ADJUSTED)
    return False


# --------------------------------------------------------- 日历导入解析（粘贴 / 文件）
norm_day = _norm_day

_KIND_ALIAS = {
    "holiday": HOLIDAY, "法定": HOLIDAY, "节日": HOLIDAY, "节假日": HOLIDAY,
    "adjusted": ADJUSTED, "调休": ADJUSTED, "上班": ADJUSTED, "调休上班": ADJUSTED,
}


def _split_line(line: str) -> list[str]:
    """按逗号 / 制表符 / 全角逗号 / 多空格切分一行。"""
    text = str(line or "").replace("\u3000", " ").strip()
    if not text:
        return []
    for sep in ("\t", ",", "，", "|", ";"):
        if sep in text:
            return [x.strip() for x in text.split(sep)]
    parts = [x for x in text.split(" ") if x.strip()]
    return parts if len(parts) > 1 else [text]


def _expand_days(first: str, year: int) -> list[str]:
    """把 2027-10-01 / 2027-10-01~2027-10-07 / 10-01 解析成日期列表。"""
    raw = str(first or "").strip().replace(" ", "")
    if not raw:
        return []
    if "~" in raw or "至" in raw or "—" in raw:
        parts = raw.replace("至", "~").replace("—", "~").split("~")
        if len(parts) != 2:
            return []
        lo = norm_day(parts[0]) or norm_day(f"{year}-{parts[0]}")
        hi = norm_day(parts[1]) or norm_day(f"{year}-{parts[1]}")
        if not lo or not hi or hi < lo:
            return []
        start = dt.date.fromisoformat(lo)
        end = dt.date.fromisoformat(hi)
        if (end - start).days > 60:
            return []
        return [(start + dt.timedelta(days=i)).isoformat()
                for i in range((end - start).days + 1)]
    day = norm_day(raw) or norm_day(f"{year}-{raw}")
    return [day] if day else []


def parse_calendar_rows(rows, year: int) -> dict:
    """解析日历导入表格。每行 [日期或日期区间, 名称, 类型(可选)]。

    返回 {entries: [{day,name,kind}], errors: [...]}
    """
    year = int(year)
    entries: list[dict] = []
    errors: list[str] = []
    seen: dict[str, str] = {}
    for idx, row in enumerate(rows or []):
        if isinstance(row, str):
            cells = _split_line(row)
        else:
            cells = [str(c or "").strip() for c in (row or [])]
        cells = [c for c in cells]
        while cells and not cells[-1]:
            cells.pop()
        if not cells:
            continue
        head = cells[0].strip()
        if not head:
            continue
        if idx == 0 and ("日期" in head or head.lower() in ("day", "date")):
            continue
        if len(cells) < 2 or not cells[1].strip():
            errors.append(f"第 {idx + 1} 行：缺少日期或名称（{head}）")
            continue
        days = _expand_days(head, year)
        if not days:
            errors.append(f"第 {idx + 1} 行：无法识别日期（{head}）")
            continue
        if any(int(d[:4]) != year for d in days):
            errors.append(f"第 {idx + 1} 行：日期不在 {year} 年（{head}）")
            continue
        name = cells[1].strip()
        kind_raw = cells[2].strip() if len(cells) > 2 else ""
        kind = _KIND_ALIAS.get(kind_raw) or _KIND_ALIAS.get(kind_raw.lower(), "")
        if not kind:
            kind = ADJUSTED if any(ch in name for ch in ("调休", "上班")) else HOLIDAY
        if kind == ADJUSTED:
            name = name or "调休上班"
        for d in days:
            if d in seen:
                errors.append(f"第 {idx + 1} 行：日期重复（{d}）")
                continue
            seen[d] = name
            entries.append({"day": d, "name": name, "kind": kind})
    return {"entries": entries, "errors": errors}


def parse_calendar_text(text: str, year: int) -> dict:
    """解析粘贴文本（CSV / TSV），忽略空行与表头。"""
    rows = []
    for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.strip():
            rows.append(_split_line(line))
    return parse_calendar_rows(rows, year)


CALENDAR_TEMPLATE_HEADER = ("日期", "名称", "类型")


def calendar_template_rows(year: int, include_adjusted: bool = False) -> list[tuple]:
    """日历导入模板示例行。"""
    y = int(year)
    rows = [
        (f"{y}-01-01", "元旦", "holiday"),
        (f"{y}-02-05~{y}-02-11", "春节", "holiday"),
        (f"{y}-04-05", "清明节", "holiday"),
        (f"{y}-05-01~{y}-05-05", "劳动节", "holiday"),
        (f"{y}-06-09", "端午节", "holiday"),
        (f"{y}-09-15~{y}-09-17", "中秋节", "holiday"),
        (f"{y}-10-01~{y}-10-07", "国庆节", "holiday"),
    ]
    if include_adjusted:
        rows.append((f"{y}-01-04", "调休上班", "adjusted"))
    return rows

