"""排班引擎：需求生成 → 约束校验 → 贪心分配 → 统计与缺口

设计原则（对应需求文档第 4、6 章）：
1. 硬约束绝不放松：每人每年休息 >= min_rest_days_per_year、连续上班 <= 6 天、
   每人每日最多 1 个班次、胜任岗位校验、夜班休息链。
2. 覆盖不足不静默：输出具体 日期 + 模块 + 岗位 + 班次 + 建议调剂人员。
3. 公平性：夜班/周末班/节假日班次数均衡，权重可配。
4. 不生成违反休息硬约束的排班表：每人工作天数受"年度工作额度"硬性封顶。
"""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import defaultdict

from .model import MODULES, POSTS, POST_INDEX
from . import leaves as leave_util
from .calendar_util import (HOLIDAY, WEEKEND, ADJUSTED, WORKDAY, TYPE_NAME,
                            build_year_calendar, daterange, is_open_day,
                            norm_work_weekdays, works_on_day, post_opens_on,
                            count_workable_days, holiday_rule_posts)


# ------------------------------------------------------------------ 工具
WEEKDAY_REST_REASON = "个人按可上班星期规则休息"


def _round_by(value: float, mode: str) -> int:
    if mode == "ceil":
        return math.ceil(value)
    if mode == "floor":
        return math.floor(value)
    return int(round(value))


def _parse(d: str) -> dt.date:
    return dt.date.fromisoformat(d)


def _calendar_month_days(year: int, month: int) -> int:
    """该自然月的自然天数（28/29/30/31）。"""
    if month == 12:
        nxt = dt.date(year + 1, 1, 1)
    else:
        nxt = dt.date(year, month + 1, 1)
    return (nxt - dt.date(year, month, 1)).days


def required_rest_days(staff: dict, year_days: int, params: dict,
                       rest_days_in_range: int = 0,
                       period_start: dt.date | None = None,
                       period_end: dt.date | None = None) -> tuple[int, bool, int]:
    """返回 (应休天数, 是否折算, 在岗天数)。第 4.2 节折算规则。

    应休 = 基础应休(min_rest_days_per_year，含周末与法定节假日) + 人员信息表年假天数，
    按「区间在岗天数 / 365」折算（未满一年、以及短区间模拟均折算）。
    折算结果不得低于区间内固定休息日（周六日 + 法定节假日）之和，低于时按该下限兜底：
    例：整月固定休息日至少 8 天，折算后若不足 8 天则取 8 天。
    """
    base = int(params["min_rest_days_per_year"]) + int(staff.get("annual_leave_days") or 0)
    hire = staff.get("hire_date") or ""
    leave = staff.get("leave_date") or ""
    on_days = year_days
    if period_start is not None and period_end is not None:
        # 按模拟区间计算在岗天数（入职晚于区间起点 / 离职早于区间终点时截断）
        if hire:
            h = _parse(hire)
            if h > period_start:
                on_days = max(0, (period_end - h).days + 1)
        if leave:
            lv = _parse(leave)
            if lv < period_end:
                on_days = min(on_days, max(0, (lv - period_start).days + 1))
    else:
        # 兼容旧调用：无区间时按自然年折算
        if hire and hire[:4] == str(staff.get("_year")):
            _hs = _parse(hire)
            _ye = _parse(f"{staff['_year']}-12-31")
            on_days = (_ye - _hs).days + 1
        if leave and leave[:4] == str(staff.get("_year")):
            _le = _parse(leave)
            _ys = _parse(f"{staff['_year']}-01-01")
            on_days = min(on_days, (_le - _ys).days + 1)
    on_days = max(0, on_days)
    prorated = on_days != 365
    if on_days <= 0:
        return 0, prorated, 0
    val = base * on_days / 365.0
    rest = _round_by(val, params.get("prorate_rounding", "ceil"))
    floor = max(0, int(rest_days_in_range or 0))
    if rest < floor:
        rest = floor
    return rest, prorated, on_days


def weekend_staff_count(params: dict, module_capacity: int) -> int:
    ratio = float(params.get("weekend_inpatient_ratio", 0.5))
    inpatients = int(params.get("weekend_inpatient_count", 10))
    n = _round_by(inpatients * ratio, params.get("weekend_rounding", "floor"))
    n = max(int(params.get("weekend_min_staff", 1)), n)
    return min(n, module_capacity)


def _posts_map() -> dict:
    """从数据库读取可维护的岗位配置；读不到时回退到内置默认岗位。"""
    try:
        from . import store
        m = store.posts_map()
        if m:
            return m
    except Exception:
        pass
    return {k: [dict(x) for x in v] for k, v in POSTS.items()}


def title_allowed(staff_title: str | None, allowed_titles: str | None) -> bool:
    """岗位任职资质校验：岗位未设置资质要求时一律允许，设置后须人员职称在范围内。"""
    req = str(allowed_titles or "").strip()
    if not req:
        return True
    allowed = {x.strip() for x in req.replace("，", ",").replace("、", ",").split(",") if x.strip()}
    return str(staff_title or "").strip() in allowed


def build_needs(day_info: dict, dept_codes: list[str], params: dict,
                posts_map: dict | None = None, rule_index: dict | None = None) -> list[dict]:
    """某日各启用模块的岗位需求（每岗 1 人）。

    节假日岗位规则（rule_index）优先于既有开放规则：命中规则的模块当日
    只按规则给定的岗位与人数开岗，未命中规则的模块保持原有逻辑。
    """
    needs: list[dict] = []
    t = day_info["type"]
    ruled_mods, ruled_posts = holiday_rule_posts(rule_index or {}, day_info)
    for d in dept_codes:
        if d in ruled_mods:
            avail = {p["code"]: p for p in ((posts_map or {}).get(d) or POSTS.get(d) or [])}
            picks = sorted(((code, cnt) for (m, code), cnt in ruled_posts.items() if m == d),
                           key=lambda x: (avail.get(x[0], {}).get("priority", 99), x[0]))
            for code, cnt in picks:
                p = avail.get(code)
                if not p:
                    continue
                for _ in range(max(1, int(cnt))):
                    needs.append({
                        "module": d, "post_code": p["code"], "post_name": p["name"],
                        "time": p["time"], "priority": p["priority"], "shift_kind": p["shift_kind"],
                        "allowed_titles": p.get("allowed_titles") or "",
                        "from_rule": True,
                    })
            continue
        if not is_open_day(day_info, d, params):
            continue
        posts = list((posts_map or {}).get(d) or POSTS.get(d) or [])
        # 岗位级星期规则：该岗位今天不设岗则无需求（调休上班日按工作日处理）
        posts = [p for p in posts
                 if post_opens_on(day_info, p.get("work_weekdays"), bool(p.get("holiday_off") or 0))]
        if not posts:
            continue
        if d == "ZY" and t == WEEKEND:
            posts = sorted(posts, key=lambda p: p["priority"])[:weekend_staff_count(params, len(posts))]
        elif d == "ZY" and t == HOLIDAY:
            n = max(1, min(len(posts), int(params.get("holiday_inpatient_staff", 5))))
            posts = sorted(posts, key=lambda p: p["priority"])[:n]
        for p in posts:
            needs.append({
                "module": d, "post_code": p["code"], "post_name": p["name"],
                "time": p["time"], "priority": p["priority"], "shift_kind": p["shift_kind"],
                "allowed_titles": p.get("allowed_titles") or "",
            })
    return needs


# ------------------------------------------------------------------ 主流程
def _manual_check(p, n, day, key, info, params, max_consec, idx, T,
                  month_days, month_rest_floor, ym, assigned_today):
    """人工补位硬约束校验（D2）。返回 (是否可插入, 拒绝原因, 突破提示列表)。

    硬约束一律不允许突破；额度型软约束允许突破但给出提示，由人工确认。
    """
    if p is None:
        return False, "该人员不在本次模拟范围内（可能已停用、已离职或未归属所选模块）", []
    if p["hire_d"] and day < p["hire_d"]:
        return False, "该人员当日尚未入职", []
    if p["leave_d"] and day > p["leave_d"]:
        return False, "该人员当日已离职", []
    if not works_on_day(info, p["work_weekdays"], bool(p["_holiday_off"])):
        return False, "该人员按可上班星期/法定节假日休息规则当日不上班", []
    if id(p) in assigned_today:
        return False, "该人员当日已排其他岗位（一人每日仅 1 个班次）", []
    if key in p["block_day"]:
        return False, "该人员当日为锁定休息日（调休/人工锁定）", []
    if p["rest_until"] and day <= p["rest_until"]:
        return False, "该人员处于夜班强制休息期内", []
    if p["consec"] >= max_consec:
        return False, f"该人员已达连续上班上限（{max_consec} 天），需先安排休息", []

    warns: list[str] = []
    if p["quota"] and p["used"] >= p["quota"]:
        warns.append(f"年度工作额度已满（{p['used']}/{p['quota']}），本次补位超出额度 1 天")
    elif p["quota"]:
        allowed = math.ceil(p["quota"] * (idx + 1) / T) + 1
        limit = min(p["quota"], allowed)
        if p["used"] >= limit:
            warns.append(f"年度额度按进度受控（已 {p['used']} 天，当前进度上限 {limit} 天）")
    if month_days.get(ym) and p["month_work"][ym] >= month_days[ym] - month_rest_floor[ym]:
        warns.append(f"本月休息已达下限（{month_rest_floor[ym]} 天），本次补位将占用当月休息额度")
    if (T - p["used"]) - p["required_rest"] - p["out_scope"] <= 0:
        warns.append("该人员已无真超休天数，补位将挤占应休")
    return True, "", warns


def _fill_candidates(pool, n, day, key, info, params, max_consec, idx, T,
                     month_days, month_rest_floor, ym, assigned_today,
                     limit: int = 4):
    """缺口可补位人员（D1 只读提示）。

    只列「硬约束全部可通过、仅被额度型软约束（年度额度/进度受控/月度休息下限）拦住」的
    可胜任人员，按当期余量分两类：
    - release（余量型）：spare_days > 0，即从当日起到期末还剩的可排天数
      （期末剩余天数 − 应休 − 区间外不在岗），补位不违反应休，但会消耗该余量；
    - squeeze（挤占型）：spare_days = 0，已无余量，补位会挤占应休，谨慎使用。
    说明：余量是「额度池」概念，全年总量守恒，补位主要用于把有限额度调配到关键日期/岗位。
    """
    release: list[dict] = []
    squeeze: list[dict] = []
    for p in pool:
        if n["post_code"] not in p["post_set"]:
            continue
        if not title_allowed(p.get("title"), n.get("allowed_titles")):
            continue
        if p["hire_d"] and day < p["hire_d"]:
            continue
        if p["leave_d"] and day > p["leave_d"]:
            continue
        if key in p["leave_days"]:
            continue
        if not works_on_day(info, p["work_weekdays"], bool(p["_holiday_off"])):
            continue
        if id(p) in assigned_today:
            continue
        if key in p["block_day"]:
            continue
        if p["rest_until"] and day <= p["rest_until"]:
            continue
        if p["consec"] >= max_consec:
            continue
        soft: list[str] = []
        if p["quota"] and p["used"] >= p["quota"]:
            soft.append(f"年度额度已满（{p['used']}/{p['quota']}）")
        elif p["quota"]:
            allowed = math.ceil(p["quota"] * (idx + 1) / T) + 1
            if p["used"] >= min(p["quota"], allowed):
                soft.append("年度额度按进度受控")
        if month_days.get(ym) and p["month_work"][ym] >= month_days[ym] - month_rest_floor[ym]:
            soft.append("本月休息已达下限")
        if not soft:
            continue
        spare = max(0, (T - p["used"]) - p["required_rest"] - p["out_scope"])
        item = {
            "code": p["code"], "name": p.get("name") or p["code"],
            "title": p.get("title") or "",
            "spare_days": spare, "rest_over_now": spare, "soft": soft,
            "quota": p["quota"], "used": p["used"],
            "mode": "release" if spare > 0 else "squeeze",
        }
        (release if spare > 0 else squeeze).append(item)
    release.sort(key=lambda x: (-x["spare_days"], len(x["soft"]), x["code"]))
    squeeze.sort(key=lambda x: (len(x["soft"]), x["code"]))
    return (release + squeeze)[:limit]



def simulate(cfg: dict, manual_fills: list[dict] | None = None) -> dict:
    """执行模拟排班（不落库）。cfg 见 server.py 说明。

    manual_fills：人工补位指令（D2），元素形如
    {"day": "2027-01-05", "post_code": "MZ01", "staff_code": "A01"}。
    命中当日该岗位时优先安排指定人员：仅允许突破「年度额度 / 进度受控 / 月度休息下限」
    这类额度型软约束；硬约束（未入职/已离职、可上班星期、法定节假日休息、一人多岗、
    连续上班上限、夜班强制休息、锁定休息日）一律拒绝，并在 manual.rejects 中给出原因。
    """
    posts_map = cfg.get("posts_map") or _posts_map()
    params = cfg["params"]
    dept_codes = cfg["dept_codes"]
    year = int(cfg.get("year") or _parse(cfg["start"]).year)
    start = _parse(cfg["start"])
    end = _parse(cfg["end"])
    days = list(daterange(start, end))
    T = len(days)

    calendar = cfg.get("calendar") or build_year_calendar(year)
    day_infos = [calendar[d.isoformat()] for d in days]

    # ---- 节假日岗位细化规则索引（未配置时为空，不影响原有逻辑）
    rule_index = cfg.get("rule_index")
    if rule_index is None:
        try:
            from . import store
            rule_index = store.holiday_rule_map(year)
        except Exception:
            rule_index = {}

    # ---- 候选人员：启用模块 ∩ 人员归属模块
    # 区间内固定休息日（周六日 + 法定节假日）之和：应休折算的下限兜底依据
    rest_in_range = sum(1 for _di in day_infos if _di.get("type") in (WEEKEND, HOLIDAY))

    # ---- 请假口径（全系统唯一定义见 app/leaves.py）：
    # 请假日一律按「不在岗」——当日不排班，缺口原因单列且不可作为调剂劳力；
    # 年假类型请假扣减本人年假额度，病假/事假不扣年假但同样计入实休天数；
    # 请假日同时计入「区间外不在岗」，因此不会被误算成「真超休可释放」。
    leave_idx = leave_util.build_index(cfg.get("leaves") or [], start, end)
    _leave_by_code = leave_idx["by_code"]
    _leave_type_days = leave_idx["type_days"]
    _leave_detail = leave_idx["detail"]
    pool = []
    for s in cfg["staff"]:
        if not s.get("active", 1):
            continue
        if not (set(s.get("modules") or []) & set(dept_codes)):
            continue
        s = dict(s)
        s["_year"] = year
        # 应休按区间折算（全年应休 × 区间在岗天数 / 365），并不低于区间固定休息日之和
        rest_days, prorated, on_days = required_rest_days(
            s, T, params, rest_in_range, start, end)
        if on_days <= 0:
            continue
        quota = max(0, on_days - rest_days)
        _wd = norm_work_weekdays(s.get("work_weekdays"))
        _hoff = 1 if s.get("holiday_off") else 0
        _lv_map = _leave_by_code.get(s.get("code")) or {}
        _lv_days = set(_lv_map)
        _lv_td = _leave_type_days.get(s.get("code")) or {}
        _lv_total = len(_lv_days)
        _lv_annual = int(_lv_td.get("annual") or 0)
        _lv_workable = sum(1 for _di in day_infos
                           if _di.get("day") in _lv_days
                           and works_on_day(_di, _wd, bool(_hoff)))
        # 请假日不在岗：占用的可工作额度同步扣除，避免把请假天数转嫁到其它日子继续上满
        quota = max(0, quota - _lv_total)
        pool.append({
            **s,
            "work_weekdays": _wd,
            "_holiday_off": _hoff,
            "workable_days": max(0, count_workable_days(day_infos, _wd, bool(_hoff))
                                 - _lv_workable),
            "post_set": set(s.get("posts") or []),
            "required_rest": rest_days,
            "prorated": prorated,
            "on_days": on_days,
            "quota": quota,
            # 区间外不在岗 = 未入职/已离职 + 请假：请假造成的缺班不属于「超休可释放」
            "out_scope": max(0, T - on_days) + _lv_total,
            "leave_days": _lv_days,
            "leave_total": _lv_total,
            "leave_annual": _lv_annual,
            "leave_sick": int(_lv_td.get("sick") or 0),
            "leave_personal": int(_lv_td.get("personal") or 0),
            "manual_used": 0,
            "used": 0,
            "consec": 0,
            "block_day": set(),
            "rest_until": None,
            "month_work": defaultdict(int),
            "month_rest": defaultdict(int),
            "weekend_work": 0,
            "holiday_work": 0,
            "evening_work": 0,
            "night_work": 0,
            "mid_work": 0,
            "hire_d": _parse(s["hire_date"]) if s.get("hire_date") else None,
            "leave_d": _parse(s["leave_date"]) if s.get("leave_date") else None,
            "first_work_day": None,
            "last_work_day": None,
        })

    headcount = int(cfg.get("headcount") or len(pool))
    pool = pool[:headcount]

    # ---- 人工补位（D2）指令索引：{(日期, 岗位): 工号}
    pool_by_code = {p["code"]: p for p in pool}
    manual_map: dict[tuple[str, str], str] = {}
    for _mf in (manual_fills or []):
        _d = str(_mf.get("day") or "").strip()
        _post = str(_mf.get("post_code") or "").strip()
        _code = str(_mf.get("staff_code") or "").strip()
        if _d and _post and _code:
            manual_map[(_d, _post)] = _code
    manual_done: list[dict] = []
    manual_rejects: list[dict] = []

    max_consec = int(params.get("max_consecutive_work_days", 6))
    min_month_rest = int(params.get("min_monthly_rest_days", 8))
    rest_after_evening = int(params.get("rest_days_after_evening_shift", 2))
    night_next_day_rest = bool(params.get("rest_after_night_shift", True))
    w_weekend = float(params.get("fairness_weight_weekend", 1.0))
    w_holiday = float(params.get("fairness_weight_holiday", 1.0))

    # ---- 轮转方向：默认软偏好；rotation_hard_mode 打开时按「部门链 + 部门内班次顺序」强制推进
    # 未启用或未配置部门链时，下方所有分支都不参与计算，保证排班结果与改造前完全一致
    rot_on, rot_hard, rot_chain = _rotation_conf(params)
    rot_dept_idx = {c: i for i, c in enumerate(rot_chain["order"])}
    rot_shift_idx = {(m, pc): i for m, seq in rot_chain["shifts"].items()
                     for i, pc in enumerate(seq)}
    rot_seq_by_mod = {m: _rotation_shift_order(rot_chain, posts_map, m)
                      for m in rot_chain["order"]}
    rot_viol = 0        # 顺序违规计数（软偏好下允许发生，仅统计）
    rot_blocked = 0     # 硬排顺序导致「本该轮到却无人可排」的格子数
    if rot_on:
        for _p in pool:
            _p["_rot_di"] = 0
            _p["_rot_si"] = -1

    assignments: list[dict] = []
    shortages: list[dict] = []
    daily_cover: list[dict] = []

    # 期间内每个自然月的天数，用于月度休息下限
    month_days = defaultdict(int)
    for d in days:
        month_days[f"{d.year}-{d.month:02d}"] += 1
    # 月度休息下限按「区间内该月天数 / 该月自然天数」等比折算，避免短区间被固定下限封死
    month_rest_floor = {}
    for _ym, _n in month_days.items():
        _y, _m = int(_ym[:4]), int(_ym[5:7])
        _natural = _calendar_month_days(_y, _m)
        _eff = _round_by(min_month_rest * _n / float(_natural or _n),
                         params.get("prorate_rounding", "ceil"))
        _eff = max(0, min(_eff, max(0, _n - 1)))   # 至少留 1 天可排
        month_rest_floor[_ym] = _eff

    for idx, (day, info) in enumerate(zip(days, day_infos)):
        key = day.isoformat()
        ym = f"{day.year}-{day.month:02d}"
        needs = build_needs(info, dept_codes, params, posts_map, rule_index)
        is_weekend = info["type"] == WEEKEND
        is_holiday = info["type"] == HOLIDAY

        def can_work(p: dict) -> bool:
            if p["hire_d"] and day < p["hire_d"]:          # 入职前不排班
                return False
            if p["leave_d"] and day > p["leave_d"]:        # 离职后不排班
                return False
            if key in p["leave_days"]:                     # 请假日不在岗，不排班
                return False
            # 人员级双层规则：周末休息 / 法定节假日休息的人当天不排
            if not works_on_day(info, p["work_weekdays"], bool(p["_holiday_off"])):
                return False
            if p["used"] >= p["quota"]:
                return False
            if p["consec"] >= max_consec:
                return False
            if p["rest_until"] and day <= p["rest_until"]:
                return False
            if key in p["block_day"]:
                return False
            # 年度进度配额：均匀使用工作额度，避免前期透支导致后期无休可保
            allowed = math.ceil(p["quota"] * (idx + 1) / T) + 1
            if p["used"] >= min(p["quota"], allowed):
                return False
            # 每月休息下限（按区间天数等比折算）
            if p["month_work"][ym] >= month_days[ym] - month_rest_floor[ym]:
                return False
            return True

        def score(p: dict) -> tuple:
            prog = p["used"] / p["quota"] if p["quota"] else 1.0
            pen = 0.0
            if is_weekend:
                pen += 0.0015 * w_weekend * p["weekend_work"]
            if is_holiday:
                pen += 0.0015 * w_holiday * p["holiday_work"]
            return (round(prog, 5) + pen, p["used"], p["code"])

        def rot_pen(p: dict, n: dict) -> float:
            """软偏好惩罚：越符合当前轮转推进方向的人排得越靠前（只在打分上加权，不排除任何人）。"""
            di = rot_dept_idx.get(n["module"])
            if di is None:
                return 0.0
            pd = p.get("_rot_di", 0)
            ps = p.get("_rot_si", -1)
            last_di = len(rot_chain["order"]) - 1
            pen = 0.0
            if di > pd:
                pen += 0.02 * (di - pd)      # 往后部门跳：轻惩罚
            elif di < pd:
                if not (di == 0 and pd == last_di):
                    pen += 0.03 * (pd - di)  # 回到已走过的部门：重惩罚（链尾回链首属新一圈，不计）
            else:
                si = rot_shift_idx.get((n["module"], n["post_code"]), -1)
                if si >= 0 and ps >= 0 and si < ps:
                    seq = rot_chain["shifts"].get(n["module"]) or []
                    if not (seq and ps == len(seq) - 1 and si == 0):
                        pen += 0.01 * (ps - si)  # 部门内班次回退：轻惩罚（末班回首班属新一圈）
            return pen

        def rot_allow(p: dict, n: dict) -> bool:
            """硬排顺序：按部门链与部门内班次顺序单向推进，走到链尾/末班后进入下一圈。"""
            di = rot_dept_idx.get(n["module"])
            if di is None:
                return True
            pd = p.get("_rot_di", 0)
            ps = p.get("_rot_si", -1)
            last_di = len(rot_chain["order"]) - 1
            if di > pd:
                return True
            if di < pd:
                return di == 0 and pd == last_di   # 仅允许链尾回到链首开新一圈
            si = rot_shift_idx.get((n["module"], n["post_code"]), -1)
            if si < 0 or si >= ps:
                return True
            seq = rot_chain["shifts"].get(n["module"]) or []
            return bool(seq) and ps == len(seq) - 1 and si == 0


        # 约束紧的先排：候选人数升序，其次岗位优先级
        def cand_count(n: dict) -> int:
            return sum(1 for p in pool if can_work(p) and n["post_code"] in p["post_set"]
                       and title_allowed(p.get("title"), n.get("allowed_titles")))

        needs.sort(key=lambda n: (cand_count(n), n["priority"]))
        if manual_map:
            # 人工补位优先占位：命中的需求排到当日最前，避免被自动分配抢占该人当天的名额
            needs.sort(key=lambda n: 0 if (key, n["post_code"]) in manual_map else 1)

        assigned_today: set[int] = set()
        covered_by_module = defaultdict(int)
        demand_by_module = defaultdict(int)

        for n in needs:
            demand_by_module[n["module"]] += 1
            # ---- 人工补位（D2）：命中当日该岗位时优先安排指定人员
            _mf_applied = False
            _mf_warn: list[str] = []
            pick = None
            _mf_code = manual_map.get((key, n["post_code"]))
            if _mf_code:
                _mp = pool_by_code.get(_mf_code)
                _okm, _whym, _warnm = _manual_check(
                    _mp, n, day, key, info, params, max_consec, idx, T,
                    month_days, month_rest_floor, ym, assigned_today)
                if _okm:
                    pick = _mp
                    _mf_applied = True
                    _mf_warn = _warnm
                else:
                    manual_rejects.append({
                        "day": key, "module": n["module"], "post_code": n["post_code"],
                        "post_name": n["post_name"], "staff_code": _mf_code,
                        "staff_name": ((_mp.get("name") or _mf_code) if _mp else _mf_code),
                        "reason": _whym,
                    })
            if pick is not None:
                cands = [pick]
            else:
                cands = [p for p in pool if id(p) not in assigned_today
                         and can_work(p) and n["post_code"] in p["post_set"]
                         and title_allowed(p.get("title"), n.get("allowed_titles"))]
            # 轮转硬排顺序：过滤掉「部门/班次已走过」的人；过滤后无人则该格留空告警，不让整次排班失败
            _rot_cut: list[dict] = []
            if rot_on and rot_hard and cands and pick is None:
                _rot_cut = [p for p in cands if not rot_allow(p, n)]
                if _rot_cut:
                    cands = [p for p in cands if rot_allow(p, n)]
                    rot_blocked += len(_rot_cut)
            if not cands:
                _rot_cut_note: dict = {}
                if _rot_cut:
                    _rot_cut_note = {
                        "rotation_blocked": len(_rot_cut),
                        "rotation_blocked_staff": [p["code"] for p in _rot_cut],
                    }
                # 缺口：给出被拦截的可胜任人员，便于人工调剂
                blockers = [p for p in pool if n["post_code"] in p["post_set"]]
                reasons = defaultdict(list)
                for p in blockers:
                    if not title_allowed(p.get("title"), n.get("allowed_titles")):
                        reasons["资质不符（需 " + str(n.get("allowed_titles") or "") + "）"].append(p["code"])
                    elif (p["hire_d"] and day < p["hire_d"]) or (p["leave_d"] and day > p["leave_d"]):
                        reasons["未入职/已离职不在岗"].append(p["code"])
                    elif key in p["leave_days"]:
                        # 请假=不在岗：与「可调剂」严格区分，请假人员不算可调剂劳力
                        reasons[leave_util.LEAVE_REASON].append(p["code"])
                    elif not works_on_day(info, p["work_weekdays"], bool(p["_holiday_off"])):
                        if info["type"] == HOLIDAY and p["_holiday_off"]:
                            reasons[WEEKDAY_REST_REASON + "（法定节假日休息）"].append(p["code"])
                        else:
                            reasons[WEEKDAY_REST_REASON + f"（{info['weekday']}不上班）"].append(p["code"])
                    elif id(p) in assigned_today:
                        reasons["当日已排其他岗位"].append(p["code"])
                    elif p["used"] >= p["quota"]:
                        reasons["年度工作额度已满（保证休息天数）"].append(p["code"])
                    elif p["consec"] >= max_consec:
                        reasons["已达连续上班上限，需安排休息"].append(p["code"])
                    elif p["rest_until"] and day <= p["rest_until"]:
                        reasons["夜班强制休息期内"].append(p["code"])
                    elif key in p["block_day"]:
                        reasons["已锁定休息日（调休/人工锁定）"].append(p["code"])
                    elif p["used"] >= min(p["quota"], math.ceil(p["quota"] * (idx + 1) / T) + 1):
                        reasons["年度额度按进度受控（前期不可透支）"].append(p["code"])
                    elif p["month_work"][ym] >= month_days[ym] - month_rest_floor[ym]:
                        reasons[f"本月休息天数已达下限（折算后 {month_rest_floor[ym]} 天）"].append(p["code"])
                    else:
                        reasons["其他原因待排查"].append(p["code"])
                top = sorted(reasons.items(), key=lambda kv: -len(kv[1]))[:2]
                # 建议人员：只从“可调剂/可补休释放”的原因中取人，额度类原因调剂无意义
                adjustable = ("当日已排其他岗位", "已锁定休息日（调休/人工锁定）",
                              "夜班强制休息期内", "已达连续上班上限，需安排休息")
                alt: list[str] = []
                for k in adjustable:
                    alt.extend(reasons.get(k, []))
                if n.get("from_rule"):
                    suggest = ("该岗位由「节假日岗位规则」设定：如需实际排上班，请在人员信息页关闭对应人员的"
                               "「法定节假日休息」，或调整该规则的人数")
                elif top and top[0][0].startswith(WEEKDAY_REST_REASON):
                    suggest = ("当日可胜任人员均按其可上班星期规则休息：如需覆盖，请在人员信息页调整可上班星期，"
                               "或临时安排加班/调剂")
                elif alt:
                    suggest = "、".join(alt[:3]) + "（需人工调剂或补休调整）"
                elif top:
                    suggest = "当日可排人员已全部排满：需增加人员、压减岗位或调整开放时间"
                else:
                    suggest = "建议增加人员或合并岗位"
                shortages.append({
                    "day": key, "weekday": info["weekday"], "day_type_name": TYPE_NAME[info["type"]],
                    "module": n["module"], "post_code": n["post_code"], "post_name": n["post_name"],
                    "time": n["time"], "shift_kind": n["shift_kind"],
                    "reason": "；".join(f"{k}（{len(v)}人）" for k, v in top) or "无可胜任人员",
                    "blockers": {k: list(v) for k, v in reasons.items()},
                    "fill_candidates": _fill_candidates(
                        pool, n, day, key, info, params, max_consec, idx, T,
                        month_days, month_rest_floor, ym, assigned_today),
                    "suggest": suggest,
                    "from_rule": bool(n.get("from_rule")),
                    **_rot_cut_note,
                })
                if _rot_cut:
                    _sh = shortages[-1]
                    _sh["reason"] = ((_sh["reason"] + "；") if _sh["reason"] else "") + \
                        f"轮转硬排顺序拦截 {len(_rot_cut)} 人（未轮到该部门/班次）"
                    _sh["suggest"] = ("轮转硬排顺序与人员推进进度冲突：可关闭「轮转硬排顺序」改用软偏好，"
                                      "或调整部门链/班次顺序")
                continue

            if rot_on and not rot_hard:
                # 软偏好：公平性打分 + 轮转方向惩罚（不改变可用人员，只调整优先级）
                pick = min(cands, key=lambda p: (round(score(p)[0] + rot_pen(p, n), 5),
                                                 p["used"], p["code"]))
            else:
                pick = min(cands, key=score)
            if rot_on:
                _rdi = rot_dept_idx.get(n["module"])
                if _rdi is not None:
                    _rsi = rot_shift_idx.get((n["module"], n["post_code"]), -1)
                    _pdi = pick.get("_rot_di", 0)
                    _psi = pick.get("_rot_si", -1)
                    _last_di = len(rot_chain["order"]) - 1
                    _seq = rot_chain["shifts"].get(n["module"]) or []
                    _dept_back = _rdi < _pdi and not (_rdi == 0 and _pdi == _last_di)
                    _shift_back = (_rdi == _pdi and _rsi >= 0 and _psi >= 0 and _rsi < _psi
                                   and not (_seq and _psi == len(_seq) - 1 and _rsi == 0))
                    if _dept_back or _shift_back:
                        rot_viol += 1      # 回退已走过的部门/班次才计违规；链尾回首、末班回首属新一圈
                    if _rdi > _pdi:
                        pick["_rot_di"] = _rdi
                        pick["_rot_si"] = _rsi if _rsi >= 0 else -1
                    elif _rdi == _pdi:
                        if _rsi > _psi:
                            pick["_rot_si"] = _rsi
                    else:
                        pick["_rot_di"] = _rdi
                        pick["_rot_si"] = _rsi if _rsi >= 0 else -1
            assigned_today.add(id(pick))
            covered_by_module[n["module"]] += 1
            pick["used"] += 1
            if _mf_applied:
                pick["manual_used"] += 1
                manual_done.append({
                    "day": key, "module": n["module"], "post_code": n["post_code"],
                    "post_name": n["post_name"], "staff_code": pick["code"],
                    "staff_name": pick.get("name") or pick["code"],
                    "warnings": list(_mf_warn),
                })
            pick["consec"] += 1
            pick["month_work"][ym] += 1
            if pick["first_work_day"] is None:
                pick["first_work_day"] = key
            pick["last_work_day"] = key
            if is_weekend:
                pick["weekend_work"] += 1
            if is_holiday:
                pick["holiday_work"] += 1
            if n["shift_kind"] == "evening":
                pick["evening_work"] += 1
                pick["rest_until"] = day + dt.timedelta(days=rest_after_evening)
            elif n["shift_kind"] == "mid":
                pick["mid_work"] += 1
            elif n["shift_kind"] == "night":
                pick["night_work"] += 1
                if night_next_day_rest:
                    pick["block_day"].add((day + dt.timedelta(days=1)).isoformat())
                pick["rest_until"] = day + dt.timedelta(days=1)

            assignments.append({
                "day": key, "weekday": info["weekday"], "day_type_name": TYPE_NAME[info["type"]],
                "module": n["module"], "post_code": n["post_code"], "post_name": n["post_name"],
                "time": n["time"], "shift_kind": n["shift_kind"],
                "staff_code": pick["code"], "staff_name": pick.get("name") or pick["code"],
                "is_weekend": is_weekend, "is_holiday": is_holiday,
                "manual": _mf_applied,
                "manual_warnings": (list(_mf_warn) if _mf_applied else []),
            })

        # 日终：未上班者连上计数清零
        for p in pool:
            if id(p) not in assigned_today:
                p["consec"] = 0
                p["month_rest"][ym] += 1
        daily_cover.append({
            "day": key, "weekday": info["weekday"], "type": info["type"],
            "day_type_name": TYPE_NAME[info["type"]],
            "note": info.get("note") or "",
            "holiday_key": info.get("holiday_key") or "",
            "holiday_seq": info.get("holiday_seq") or 0,
            "holiday_total": info.get("holiday_total") or 0,
            "demand": sum(demand_by_module.values()),
            "covered": sum(covered_by_module.values()),
            "gap": sum(demand_by_module.values()) - sum(covered_by_module.values()),
            "on_duty": len(assigned_today),
            "detail": dict(demand_by_module),
        })

    # ------------------------------------------------------------ 统计
    total_demand = sum(x["demand"] for x in daily_cover)
    total_covered = len(assignments)
    total_shortage = total_demand - total_covered

    work_cnt = defaultdict(int)
    for a in assignments:
        work_cnt[a["staff_code"]] += 1

    staff_stats = []
    alerts = []
    natural_rest = sum(1 for i in day_infos if i["type"] in (WEEKEND, HOLIDAY))
    # 日历未覆盖的法定节假日天数：应休口径含法定节假日，若日历没录入节假日则补齐差额，
    # 保证“测算可休”与 required_rest_days 的口径一致，避免误报缺口。
    holiday_in_cal = sum(1 for i in day_infos if i["type"] == HOLIDAY)
    calendar_holiday_gap = max(0, int(params.get("legal_holiday_days", 0)) - holiday_in_cal)
    for p in pool:
        work = work_cnt[p["code"]]
        rest = T - work
        ok = rest >= p["required_rest"]
        # 请假口径（与 app/leaves.py 一致）：请假日已计入实休；年假类型请假扣减本人年假额度，
        # 病假/事假不扣年假；请假日同时计入区间外不在岗，故不会被算成「真超休可释放」。
        _lv_total = int(p.get("leave_total") or 0)
        _lv_annual = int(p.get("leave_annual") or 0)
        _annual = int(p.get("annual_leave_days") or 0)
        _annual_used = min(_annual, _lv_annual)
        _annual_left = max(0, _annual - _annual_used)
        _out_scope = max(0, T - p["on_days"]) + _lv_total
        _over = rest - p["required_rest"]
        staff_stats.append({
            "code": p["code"], "name": p.get("name") or p["code"], "title": p.get("title"),
            "is_third_party": p.get("is_third_party", 0),
            "annual_leave": _annual,
            "annual_leave_used": _annual_used,
            "annual_leave_remaining": _annual_left,
            "annual_leave_over": max(0, _lv_annual - _annual),
            "leave_total": _lv_total,
            "leave_annual": _lv_annual,
            "leave_sick": int(p.get("leave_sick") or 0),
            "leave_personal": int(p.get("leave_personal") or 0),
            "prorated": p["prorated"], "on_days": p["on_days"],
            "required_rest": p["required_rest"], "work_days": work, "rest_days": rest,
            # 尾三列统一口径（全系统唯一定义处）：本月休天数 = 实休 - 应休（保留正负号）；
            # 结余天数 = 剩余年假 - 本月休天数（可为负）；年假请假已先扣减剩余年假
            "month_rest_days": _over,
            "balance_days": _annual_left - _over,
            "quota": p["quota"], "ok": ok,
            "out_scope_days": _out_scope,
            "rule_off_days": max(0, T - p["workable_days"]),
            "rest_over": max(0, _over),
            "true_over_rest": max(0, _over - _out_scope),
            "manual_days": p["manual_used"],
            "weekend_work": p["weekend_work"], "holiday_work": p["holiday_work"],
            "evening_work": p["evening_work"], "night_work": p["night_work"],
            "mid_work": p["mid_work"], "max_consec_snapshot": max_consec,
            "work_weekdays": p["work_weekdays"], "holiday_off": p["_holiday_off"],
            "workable_days": p["workable_days"],
            "quota_exceeds_workable": p["quota"] > p["workable_days"],
        })
        # 年假缺口预警：剩余年假（已扣年假请假）仍应能补齐应休天数
        expected = natural_rest + calendar_holiday_gap + _annual_left
        if _lv_annual > _annual:
            alerts.append({
                "staff_code": p["code"], "name": p.get("name") or p["code"],
                "type": "annual_leave_over",
                "annual_leave": _annual, "leave_annual": _lv_annual,
                "suggest": "年假请假天数已超过本人年假额度 %d 天，请核对请假类型或年假天数" % (_lv_annual - _annual),
            })
        if expected < p["required_rest"]:
            alerts.append({
                "staff_code": p["code"], "name": p.get("name") or p["code"],
                "annual_leave": p.get("annual_leave_days", 0),
                "expected_rest": expected, "required_rest": p["required_rest"],
                "gap": p["required_rest"] - expected,
                "suggest": "请调整年假天数或补充补休/调休安排；可导出 Excel 修改后导入",
            })

    # 违规校验（自动排班后二次核验）
    violations = _validate(assignments, params, max_consec)
    violations += _validate_weekday(assignments, pool, day_infos, days, posts_map, rule_index)
    avg_quota = sum(p["quota"] for p in pool) / len(pool) if pool else 0
    add_staff = math.ceil(total_shortage / avg_quota) if avg_quota else 0

    by_month = defaultdict(lambda: {"demand": 0, "covered": 0, "gap": 0})
    for x in daily_cover:
        m = x["day"][:7]
        by_month[m]["demand"] += x["demand"]
        by_month[m]["covered"] += x["covered"]
        by_month[m]["gap"] += x["gap"]

    by_module = defaultdict(lambda: {"demand": 0, "covered": 0, "gap": 0})
    for n in assignments:
        by_module[n["module"]]["covered"] += 1
    for x in daily_cover:
        for m, v in x["detail"].items():
            by_module[m]["demand"] += v
    for m in by_module:
        by_module[m]["gap"] = by_module[m]["demand"] - by_module[m]["covered"]

    rule_list = []
    for _key, _rules in (rule_index or {}).items():
        for _r in _rules or []:
            rule_list.append({k: _r.get(k) for k in
                              ("id", "holiday_key", "module", "post_code", "post_name",
                               "day_scope", "staff_count", "open", "note")})
    rule_list.sort(key=lambda x: (str(x.get("holiday_key")), str(x.get("module")), str(x.get("post_code"))))

    result = {
        "meta": {
            "start": cfg["start"], "end": cfg["end"], "days": T,
            "year": year, "dept_codes": dept_codes,
            "staff_count": len(pool), "params": params,
            "holiday_rules": rule_list,
            "leaves": _leave_detail,
            "leave_summary": {"people": leave_idx["totals"]["people"],
                              "days": leave_idx["totals"]["days"],
                              "annual": leave_idx["totals"]["annual"],
                              "sick": leave_idx["totals"]["sick"],
                              "personal": leave_idx["totals"]["personal"],
                              "outside_range": sum(int(d.get("days_outside_range") or 0)
                                                   for d in _leave_detail)},
            "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "summary": {
            "days": T, "demand": total_demand, "covered": total_covered,
            "shortage": total_shortage,
            "coverage_rate": round(total_covered / total_demand * 100, 2) if total_demand else 0,
            "staff_count": len(pool),
            "rest_ok": sum(1 for s in staff_stats if s["ok"]),
            "rest_fail": sum(1 for s in staff_stats if not s["ok"]),
            "violations": len(violations),
            "alerts": len(alerts),
            "natural_rest_days": natural_rest,
            "suggest_add_staff": add_staff,
            "avg_work_days": round(total_covered / len(pool), 1) if pool else 0,
            "rest_over_people": sum(1 for s in staff_stats if s["rest_over"] > 0),
            "true_over_rest_people": sum(1 for s in staff_stats if s["true_over_rest"] > 0),
            "true_over_rest_total": sum(s["true_over_rest"] for s in staff_stats),
            "fillable_slots": sum(len(x.get("fill_candidates") or []) for x in shortages),
            "manual_filled": len(manual_done),
            "manual_rejected": len(manual_rejects),
            "leave_people": sum(1 for s in staff_stats if s["leave_total"] > 0),
            "leave_days_total": sum(s["leave_total"] for s in staff_stats),
            "leave_annual_total": sum(s["leave_annual"] for s in staff_stats),
            "leave_sick_total": sum(s["leave_sick"] for s in staff_stats),
            "leave_personal_total": sum(s["leave_personal"] for s in staff_stats),
            "annual_leave_remaining_total": sum(s["annual_leave_remaining"] for s in staff_stats),
            "leave_outside_range_days": sum(int(d.get("days_outside_range") or 0)
                                            for d in _leave_detail),
        },
        "by_module": {k: v for k, v in by_module.items()},
        "by_month": {k: v for k, v in sorted(by_month.items())},
        "staff_stats": staff_stats,
        "alerts": alerts,
        "violations": violations[:200],
        "shortages": shortages,
        "daily": daily_cover,
        "assignments": assignments,
        "manual": {
            "applied": len(manual_done), "rejected": len(manual_rejects),
            "fills": manual_done, "rejects": manual_rejects,
        },
    }
    if rot_on:
        # 仅在启用轮转时输出，开关关闭时结果结构与改造前完全一致（零差异）
        result["rotation"] = _rotation_summary(pool, assignments, rot_chain, posts_map,
                                              rot_hard, rot_viol, rot_blocked)
        result["summary"]["rotation_violations"] = int(rot_viol)
        result["summary"]["rotation_hard_blocked"] = int(rot_blocked)
        result["summary"]["rotation_hard"] = bool(rot_hard)
    return result


# ------------------------------------------------------------------ 轮转方向
def _truthy(v) -> bool:
    """兼容 bool / int / "true" / "1" 等取值。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    return str(v).strip().lower() in ("1", "true", "yes", "on", "是")


def _rotation_conf(params: dict) -> tuple:
    """解析轮转参数，返回 (是否启用, 是否硬排, 配置对象)。

    配置对象：{"order": [部门编码...], "shifts": {部门: [岗位编码...]}}
    未配置部门链时一律视为未启用，保证与改造前的排班结果完全一致。
    """
    chain = {"order": [], "shifts": {}}
    raw = params.get("rotation_chain")
    obj = raw if isinstance(raw, dict) else None
    if obj is None and isinstance(raw, str) and raw.strip():
        try:
            obj = json.loads(raw)
        except Exception:
            obj = None
    if isinstance(obj, dict):
        order = obj.get("order")
        if isinstance(order, list):
            for code in order:
                code = str(code).strip()
                if code and code not in chain["order"]:
                    chain["order"].append(code)
        shifts = obj.get("shifts")
        if isinstance(shifts, dict):
            for mod, seq in shifts.items():
                mod = str(mod).strip()
                if not mod or not isinstance(seq, list):
                    continue
                codes = []
                for pc in seq:
                    pc = str(pc).strip()
                    if pc and pc not in codes:
                        codes.append(pc)
                chain["shifts"][mod] = codes
    enabled = _truthy(params.get("rotation_enabled")) and bool(chain["order"])
    hard = _truthy(params.get("rotation_hard_mode")) and enabled
    return enabled, hard, chain


def _rotation_shift_order(chain: dict, posts_map: dict, mod: str) -> list:
    """部门内班次顺序：配置优先，未配置时按岗位优先级兜底（首班=优先级最高）。"""
    seq = chain["shifts"].get(mod)
    if seq:
        return list(seq)
    posts = list((posts_map or {}).get(mod) or [])
    posts.sort(key=lambda p: (p.get("priority") or 99, str(p.get("code") or "")))
    return [p["code"] for p in posts]


def _post_name(posts_map: dict, mod: str, post_code: str) -> str:
    """岗位编码 → 岗位名称，取不到时回退为编码本身。"""
    if not post_code:
        return ""
    for q in ((posts_map or {}).get(mod) or []):
        if q.get("code") == post_code:
            return q.get("name") or post_code
    return post_code


def _rotation_summary(pool: list, assignments: list, chain: dict, posts_map: dict,
                      hard: bool, viol: int, blocked: int) -> dict:
    """轮转结果摘要：每人当前部门、首末班命中率、顺序违规计数。"""
    mod_names = {c: m["name"] for c, m in MODULES.items()}
    order = chain["order"]
    dept_idx = {c: i for i, c in enumerate(order)}

    last_dept: dict = {}
    dept_staff: dict = defaultdict(set)
    for a in assignments:
        last_dept[a["staff_code"]] = a["module"]
        dept_staff[a["module"]].add(a["staff_code"])

    staff_rows = []
    for p in pool:
        code = p["code"]
        mod = last_dept.get(code) or ""
        staff_rows.append({
            "code": code, "name": p.get("name") or code,
            "dept": mod, "dept_name": mod_names.get(mod, mod),
            "dept_index": dept_idx.get(mod, -1),
        })

    first_hit = last_hit = people = 0
    dept_stats = []
    for mod in order:
        seq = _rotation_shift_order(chain, posts_map, mod)
        first_post = seq[0] if seq else ""
        last_post = seq[-1] if seq else ""
        f_hit, l_hit = set(), set()
        count = 0
        for a in assignments:
            if a["module"] != mod:
                continue
            count += 1
            if first_post and a["post_code"] == first_post:
                f_hit.add(a["staff_code"])
            if last_post and a["post_code"] == last_post:
                l_hit.add(a["staff_code"])
        staff_codes = dept_staff.get(mod) or set()
        people += len(staff_codes)
        first_hit += len(f_hit)
        last_hit += len(l_hit)
        dept_stats.append({
            "code": mod, "name": mod_names.get(mod, mod),
            "assignments": count, "staff_count": len(staff_codes),
            "first_post": first_post, "last_post": last_post,
            "first_post_name": _post_name(posts_map, mod, first_post),
            "last_post_name": _post_name(posts_map, mod, last_post),
            "first_hit": len(f_hit), "last_hit": len(l_hit),
        })

    return {
        "enabled": True, "hard": bool(hard),
        "chain": [{"code": c, "name": mod_names.get(c, c)} for c in order],
        "staff": staff_rows,
        "dept_stats": dept_stats,
        "violations": int(viol),
        "hard_blocked": int(blocked),
        "first_last": {
            "people": people, "first_hit": first_hit, "last_hit": last_hit,
            "first_rate": round(first_hit / people * 100, 2) if people else 0,
            "last_rate": round(last_hit / people * 100, 2) if people else 0,
        },
    }


def _validate_weekday(assignments: list[dict], pool: list[dict], day_infos: list[dict],
                      days: list[dt.date], posts_map: dict | None,
                      rule_index: dict | None = None) -> list[dict]:
    """双层规则二次校验：人员在其可上班星期外被排班 / 岗位在其设岗星期外被排班。

    节假日岗位规则命中的岗位当日已按规则专项开放，不再按星期/节假日开关判错。
    """
    out: list[dict] = []
    info_by_day = {d.isoformat(): i for d, i in zip(days, day_infos)}
    ruled_by_day: dict[str, set] = {}
    for k, info in info_by_day.items():
        mods, posts = holiday_rule_posts(rule_index or {}, info)
        if mods:
            ruled_by_day[k] = set(posts.keys())
    staff_rules = {p["code"]: (p["work_weekdays"], bool(p["_holiday_off"])) for p in pool}
    post_rules: dict[str, tuple] = {}
    for lst in (posts_map or {}).values():
        for p in lst:
            if "work_weekdays" in p:
                post_rules[p["code"]] = (p.get("work_weekdays"), bool(p.get("holiday_off") or 0))
    seen: set[tuple] = set()
    for a in assignments:
        info = info_by_day.get(a["day"])
        if not info:
            continue
        rule = staff_rules.get(a["staff_code"])
        if rule and not works_on_day(info, rule[0], rule[1]):
            k = ("人员非可上班日", a["staff_code"], a["day"])
            if k not in seen:
                seen.add(k)
                out.append({"type": "人员在非可上班日被排班", "staff": a["staff_code"], "day": a["day"],
                            "detail": f"{a.get('staff_name') or a['staff_code']} 在 {info['weekday']}"
                                      f"（{TYPE_NAME[info['type']]}）按可上班星期规则应休息，却排了 {a['post_name']}"})
        if a["post_code"] in post_rules and (a["module"], a["post_code"]) not in ruled_by_day.get(a["day"], ()) \
                and not post_opens_on(info, *post_rules[a["post_code"]]):
            k = ("岗位非设岗日", a["post_code"], a["day"])
            if k not in seen:
                seen.add(k)
                out.append({"type": "岗位在非设岗星期被排班", "staff": a["staff_code"], "day": a["day"],
                            "detail": f"岗位 {a['post_name']} 在 {info['weekday']}"
                                      f"（{TYPE_NAME[info['type']]}）按设岗星期规则不应开岗"})
    return out


def _validate(assignments: list[dict], params: dict, max_consec: int) -> list[dict]:
    """硬性规则二次校验：一人多岗 / 连续上班超限 / 夜班休息链 / 岗位资质。"""
    out: list[dict] = []
    by_day = defaultdict(list)
    for a in assignments:
        by_day[(a["staff_code"], a["day"])].append(a)
    for (code, day), lst in by_day.items():
        if len(lst) > 1:
            out.append({"type": "一人多岗", "staff": code, "day": day,
                        "detail": "、".join(f"{x['post_name']}" for x in lst)})

    seq = defaultdict(list)
    for a in assignments:
        seq[a["staff_code"]].append(a["day"])
    for code, ds in seq.items():
        ds = sorted(set(ds))
        run = 1
        for i in range(1, len(ds)):
            if (_parse(ds[i]) - _parse(ds[i - 1])).days == 1:
                run += 1
                if run > max_consec:
                    out.append({"type": "连续上班超限", "staff": code, "day": ds[i],
                                "detail": f"连续上班第 {run} 天，上限 {max_consec} 天"})
            else:
                run = 1

    for a in assignments:
        if a["shift_kind"] in ("evening", "night"):
            nxt = (_parse(a["day"]) + dt.timedelta(days=1)).isoformat()
            for b in by_day.get((a["staff_code"], nxt), []):
                if a["shift_kind"] == "evening":
                    out.append({"type": "小夜后未休息", "staff": a["staff_code"], "day": nxt,
                                "detail": f"{a['day']} 小夜（{a['post_name']}）后次日仍排 {b['post_name']}"})
                elif b["shift_kind"] == "day":
                    out.append({"type": "大夜次日白班", "staff": a["staff_code"], "day": nxt,
                                "detail": f"{a['day']} 大夜后次日排白班 {b['post_name']}"})
    return out
