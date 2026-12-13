"""请假登记与请假口径工具（全系统唯一定义处）

口径（模拟试算、正式排班、KPI/统计、导出 Excel 共用，禁止在别处另立标准）：

1. 请假日一律按「不在岗」处理
   - 当日不参与排班；
   - 当日不计入可工作额度，因此请假造成的缺班不会被算成「真超休可释放」，
     也不会虚增 shortages 里的可释放天数；
   - 请假日计入「实休天数」（rest_days / 本月休天数），因为当日确实没有上班。

2. 请假分类型
   - annual（年假）：请假日数从本人年假额度 annual_leave_days 中扣减，
     结余天数按「剩余年假 − 本月超休」计算；
   - sick（病假）/ personal（事假）：不扣年假额度，但同样计入实休天数。

3. 具体落地
   - 引擎侧：请假日从 can_work / _fill_candidates 中直接排除，缺口原因单独标注
     「当日请假（不在岗）」，且不进入可调剂人员清单；
   - 统计侧：out_scope_days 增加请假日数（与未入职/已离职同类），
     true_over_rest 因此不会被请假撑大。
"""
from __future__ import annotations

import datetime as dt

# 类型定义：code 落库，name 供展示（顺序即前端下拉顺序）
LEAVE_TYPES = (("annual", "年假"), ("sick", "病假"), ("personal", "事假"))
LEAVE_TYPE_NAME = dict(LEAVE_TYPES)
LEAVE_TYPE_ORDER = tuple(code for code, _ in LEAVE_TYPES)
LEAVE_TYPE_ALIASES = {
    "annual": "annual", "年假": "annual", "annual_leave": "annual", "leave": "annual", "a": "annual",
    "sick": "sick", "病假": "sick", "s": "sick",
    "personal": "personal", "事假": "personal", "p": "personal", "affair": "personal",
}
# 缺口原因文案（引擎与导出共用，避免文案漂移）
LEAVE_REASON = "当日请假（不在岗）"


def norm_type(value) -> str:
    """把类型入参规整为 annual / sick / personal；未知值按「事假」处理，避免误扣年假。"""
    v = str(value or "").strip()
    if not v:
        return "personal"
    key = v.lower() if v.isascii() else v
    return LEAVE_TYPE_ALIASES.get(key, "personal")


def type_name(value) -> str:
    return LEAVE_TYPE_NAME.get(norm_type(value), "事假")


def parse_day(value):
    """宽松解析日期为 date；无法解析返回 None。支持 date/datetime/2027-1-5/2027/1/5。"""
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    s = str(value).strip().replace("/", "-").replace(".", "-")
    if len(s) >= 10:
        s = s[:10]
    parts = s.split("-")
    if len(parts) == 3:
        try:
            return dt.date(int(parts[0]), int(parts[1]), int(parts[2]))
        except ValueError:
            return None
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        return None


def day_range(start, end) -> list[str]:
    """闭区间日期列表（含首尾）；非法区间返回空列表。"""
    s, e = parse_day(start), parse_day(end)
    if not s or not e or e < s:
        return []
    out, cur = [], s
    while cur <= e:
        out.append(cur.strftime("%Y-%m-%d"))
        cur += dt.timedelta(days=1)
    return out


def normalize_record(rec: dict) -> dict:
    """规整单条请假记录；非法时抛 ValueError（中文原因，可直接回给前端）。"""
    rec = dict(rec or {})
    code = str(rec.get("staff_code") or rec.get("code") or "").strip()
    if not code:
        raise ValueError("请假记录缺少工号（staff_code）")
    typ = norm_type(rec.get("leave_type") or rec.get("type"))
    s = parse_day(rec.get("start_date") or rec.get("start"))
    e = parse_day(rec.get("end_date") or rec.get("end"))
    if not s or not e:
        raise ValueError(f"{code} 的请假起止日期不完整或不是 YYYY-MM-DD 格式")
    if e < s:
        raise ValueError(f"{code} 的请假结束日期早于开始日期")
    return {
        "staff_code": code,
        "staff_name": str(rec.get("staff_name") or rec.get("name") or "").strip(),
        "leave_type": typ,
        "leave_type_name": type_name(typ),
        "start_date": s.strftime("%Y-%m-%d"),
        "end_date": e.strftime("%Y-%m-%d"),
        "days": (e - s).days + 1,
        "status": str(rec.get("status") or "active"),
        "note": str(rec.get("note") or ""),
    }


def normalize_records(records) -> list[dict]:
    """批量规整并去重（同人同类型同区间只保留一条）。"""
    out, seen = [], set()
    for i, rec in enumerate(records or []):
        if not isinstance(rec, dict):
            continue
        try:
            n = normalize_record(rec)
        except ValueError as err:
            raise ValueError(f"第 {i + 1} 条请假记录：{err}")
        key = (n["staff_code"], n["leave_type"], n["start_date"], n["end_date"])
        if key in seen:
            continue
        seen.add(key)
        out.append(n)
    return out


def build_index(records, start=None, end=None) -> dict:
    """展开请假记录为按人 / 按日索引；可限定统计区间（区间外天数不计入本次统计）。

    返回：
      by_code      {staff_code: {day: leave_type}}   仅含区间内日期
      type_days    {staff_code: {annual/sick/personal: n}}
      total_days   {staff_code: n}
      detail       [{...记录..., days_in_range: n}]  区间内有效记录
      totals       {"people": n, "days": n, "annual": n, "sick": n, "personal": n}
    """
    lo, hi = parse_day(start), parse_day(end)
    lo_s = lo.strftime("%Y-%m-%d") if lo else ""
    hi_s = hi.strftime("%Y-%m-%d") if hi else ""
    by_code: dict[str, dict[str, str]] = {}
    detail: list[dict] = []
    for rec in normalize_records(records):
        days = day_range(rec["start_date"], rec["end_date"])
        eff, outside = 0, 0
        m = by_code.setdefault(rec["staff_code"], {})
        for d in days:
            if (lo_s and d < lo_s) or (hi_s and d > hi_s):
                outside += 1
                continue
            eff += 1
            m.setdefault(d, rec["leave_type"])
        if not eff:
            continue
        detail.append(dict(rec, days_in_range=eff, days_outside_range=outside))
    type_days: dict[str, dict[str, int]] = {}
    total_days: dict[str, int] = {}
    for code, m in by_code.items():
        if not m:
            by_code[code] = {}
            continue
        td = {t: 0 for t in LEAVE_TYPE_ORDER}
        for _d, t in m.items():
            td[t] = td.get(t, 0) + 1
        type_days[code] = td
        total_days[code] = len(m)
    totals = {"people": 0, "days": 0, "annual": 0, "sick": 0, "personal": 0}
    for code, n in total_days.items():
        if not n:
            continue
        totals["people"] += 1
        totals["days"] += n
        for t, v in type_days.get(code, {}).items():
            totals[t] = totals.get(t, 0) + v
    return {"by_code": by_code, "type_days": type_days, "total_days": total_days,
            "detail": detail, "totals": totals}


def parse_import_rows(rows) -> tuple[list[dict], list[str]]:
    """解析请假导入二维表（含表头），返回 (记录列表, 错误列表)。

    兼容列名：工号/姓名/类型/开始日期/结束日期/天数/状态/备注，
    以及 staff_code/name/leave_type/start_date/end_date 等英文列名。
    """
    if not rows:
        return [], ["导入文件为空"]
    head = [str(c or "").strip().lower() for c in rows[0]]
    alias = {
        "staff_code": ("工号", "staff_code", "code", "人员工号"),
        "staff_name": ("姓名", "staff_name", "name", "人员"),
        "leave_type": ("类型", "请假类型", "leave_type", "type"),
        "start_date": ("开始日期", "起始日期", "start_date", "start"),
        "end_date": ("结束日期", "截止日期", "end_date", "end"),
        "note": ("备注", "note", "说明"),
        "status": ("状态", "status"),
    }
    pos: dict[str, int] = {}
    for field, names in alias.items():
        for i, h in enumerate(head):
            if h in [n.lower() for n in names]:
                pos[field] = i
                break
    if "staff_code" not in pos or "start_date" not in pos or "end_date" not in pos:
        return [], ["表头需至少包含：工号、开始日期、结束日期（类型可缺省，缺省按事假）"]
    out, errors = [], []
    for r_no, row in enumerate(rows[1:], start=2):
        cells = ["" if c is None else str(c).strip() for c in row]

        def cell(field):
            i = pos.get(field)
            if i is None or i >= len(cells):
                return ""
            return cells[i]

        if not cell("staff_code") and not cell("start_date"):
            continue
        try:
            out.append(normalize_record({
                "staff_code": cell("staff_code"), "staff_name": cell("staff_name"),
                "leave_type": cell("leave_type"), "start_date": cell("start_date"),
                "end_date": cell("end_date"), "note": cell("note"),
                "status": cell("status") or "active",
            }))
        except ValueError as err:
            errors.append(f"第 {r_no} 行：{err}")
    return out, errors
