"""Excel / CSV 导出（openpyxl，缺失时自动降级为 CSV）"""
from __future__ import annotations

import csv
import io
import os

from .calendar_util import work_weekdays_text, day_scope_text
from . import leaves as leave_util

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill
    from openpyxl.utils import get_column_letter
    HAS_OPENPYXL = True
except Exception:                                        # pragma: no cover
    HAS_OPENPYXL = False

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPORT_DIR = os.path.join(BASE_DIR, "exports")

HEAD_FILL = PatternFill("solid", fgColor="DCE6F1") if HAS_OPENPYXL else None
# 排班表日期表头的日期类型底色：周末 / 法定节假日 / 调休上班日
DAY_TYPE_FILL = {"weekend": "FFF2CC", "holiday": "FFD9D9", "adjusted": "E2EFDA"}


def _sheet(wb, title, headers, rows, widths=None, sub_headers=None):
    """创建输出表。sub_headers 非空时生成双行表头：第 1 行 headers、第 2 行 sub_headers。"""
    ws = wb.create_sheet(title=title[:31])
    ws.append(headers)
    head_rows = 1
    if sub_headers:
        ws.append(list(sub_headers))
        head_rows = 2
    for c in range(1, len(headers) + 1):
        for r in range(1, head_rows + 1):
            cell = ws.cell(row=r, column=c)
            cell.font = Font(bold=True)
            cell.fill = HEAD_FILL
            cell.alignment = Alignment(horizontal="center", vertical="center")
    for r in rows:
        ws.append(r)
    ws.freeze_panes = "A3" if sub_headers else "A2"
    for i in range(1, len(headers) + 1):
        w = (widths or {}).get(i, 14)
        ws.column_dimensions[get_column_letter(i)].width = w
    return ws


def _result_tables(result: dict) -> list:
    """把导出结果展开为表定义，xlsx 与 CSV 降级共用同一份表头 / 行数据。"""
    tables = []
    # 展示用「人员」列统一显示姓名；工号仅用于排班矩阵等内部索引匹配
    name_by_code = {s["code"]: s["name"] for s in result["staff_stats"]}

    # 1 排班表（按人 × 日 透视；第 1 行表头为日期，第 2 行表头为星期）
    days = [d["day"] for d in result["daily"]]
    weekdays = [d.get("weekday") or "" for d in result["daily"]]
    day_types = [d.get("type") or "" for d in result["daily"]]
    # 日期表头只显示月内「日」，对齐排班考勤表；跨月区间退化为「月/日」避免日号重复
    months = {d[:7] for d in days}
    if len(months) > 1:
        day_labels = [f"{int(d[5:7])}/{int(d[8:10])}" for d in days]
    else:
        day_labels = [int(d[8:10]) for d in days]
    staffs = [s["code"] for s in result["staff_stats"]]
    grid = {s: {d: "" for d in days} for s in staffs}
    for a in result["assignments"]:
        grid.setdefault(a["staff_code"], {}).setdefault(a["day"], "")
        grid[a["staff_code"]][a["day"]] = a["post_name"]
    # 请假（不在岗）：与模拟排班矩阵、正式排班明细同一口径（唯一定义见 app/leaves.py）
    # 格内优先显示请假类型（年假 / 病假 / 事假），无请假显示岗位，最后才是「休」
    leave_map: dict[tuple, str] = {}
    for x in (result.get("meta") or {}).get("leaves") or []:
        code = str(x.get("staff_code") or "")
        s_day = str(x.get("start_date") or "")
        e_day = str(x.get("end_date") or "")
        if not code or not s_day or not e_day:
            continue
        nm = x.get("leave_type_name") or leave_util.type_name(x.get("leave_type"))
        for d in days:
            if d < s_day or d > e_day:
                continue
            prev = leave_map.get((code, d))
            leave_map[(code, d)] = (prev if nm in prev else f"{prev}、{nm}") if prev else nm
    # 固定列：实休天数含请假（口径见 app/leaves.py）；年假天数 / 剩余年假 / 本月休天数 与界面同一口径
    # 「请假天数」「结余天数」两列已按需求从排班表移除，与模拟排班界面、正式排班明细保持一致
    header = ["人员", "应休天数", "实休天数", "年假天数", "剩余年假",
              "本月休天数"] + day_labels
    sub_header = [""] * 6 + [(w[1:] if w.startswith("周") else (w or "-")) for w in weekdays]
    rows = []
    for s in result["staff_stats"]:
        line = [s["name"], s["required_rest"], s["rest_days"], s["annual_leave"],
                s.get("annual_leave_remaining", s["annual_leave"]),
                s["month_rest_days"]]
        for d in days:
            line.append(leave_map.get((s["code"], d))
                        or grid.get(s["code"], {}).get(d) or "休")
        rows.append(line)
    tables.append({"title": "排班表", "headers": header, "sub_headers": sub_header, "rows": rows,
                   "widths": {i: 11 for i in range(len(header) - len(day_labels) + 1,
                                                     len(header) + 1)},
                   "fixed_cols": len(header) - len(day_labels),
                   "day_types": day_types})

    # 2 个人休息统计
    tables.append({"title": "个人休息统计",
                   "headers": ["人员", "资质", "第三方", "年假天数", "剩余年假", "请假天数",
                               "年假请假", "病假", "事假", "在岗天数", "应休天数", "工作天数",
                               "休息天数", "本月休天数", "结余天数", "是否达标",
                               "周末班", "节假日班", "小夜班", "大夜班"],
                   "rows": [[s["name"], s["title"], "是" if s["is_third_party"] else "否",
                             s["annual_leave"],
                             s.get("annual_leave_remaining", s["annual_leave"]),
                             s.get("leave_total", 0), s.get("leave_annual", 0),
                             s.get("leave_sick", 0), s.get("leave_personal", 0),
                             s["on_days"], s["required_rest"], s["work_days"],
                             s["rest_days"], s["month_rest_days"], s["balance_days"],
                             "达标" if s["ok"] else "未达标", s["weekend_work"],
                             s["holiday_work"], s["evening_work"], s["night_work"]]
                            for s in result["staff_stats"]],
                   "widths": {1: 12, 2: 12, 4: 10, 5: 10, 6: 10, 7: 10, 8: 8, 9: 8}})

    # 2.1 请假明细（与引擎 meta.leaves 同一份数据，导出与试算口径一致）
    lv_detail = (result.get("meta") or {}).get("leaves") or []
    if lv_detail:
        tables.append({"title": "请假明细",
                       "headers": ["人员", "工号", "请假类型", "开始日期", "结束日期",
                                   "区间内天数", "区间外天数", "备注"],
                       "rows": [[d.get("staff_name") or d.get("staff_code"),
                                 d.get("staff_code"), d.get("leave_type_name") or d.get("leave_type"),
                                 d.get("start_date"), d.get("end_date"),
                                 d.get("days_in_range", 0), d.get("days_outside_range", 0),
                                 d.get("note") or ""] for d in lv_detail],
                       "widths": {1: 12, 2: 12, 4: 14, 5: 14, 6: 12, 7: 12, 8: 30}})

    # 3 岗位缺口表
    tables.append({"title": "岗位缺口表",
                   "headers": ["日期", "星期", "日期类型", "岗位", "班次时间", "缺口原因", "建议调剂人员"],
                   "rows": [[s["day"], s["weekday"], s["day_type_name"], s["post_name"], s["time"],
                             s["reason"], s["suggest"]] for s in result["shortages"]],
                   "widths": {1: 12, 4: 16, 5: 18, 6: 40, 7: 30}})

    # 4 模块覆盖率
    tables.append({"title": "模块覆盖率",
                   "headers": ["模块", "需求班次", "已覆盖", "缺口", "覆盖率"],
                   "rows": [[m, v["demand"], v["covered"], v["gap"],
                             f"{v['covered'] / v['demand'] * 100:.2f}%" if v["demand"] else "-"]
                            for m, v in result["by_module"].items()]})

    # 5 月度明细
    tables.append({"title": "月度明细",
                   "headers": ["月份", "需求班次", "已覆盖", "缺口"],
                   "rows": [[k, v["demand"], v["covered"], v["gap"]]
                            for k, v in result["by_month"].items()]})

    # 6 年假缺口清单（可直接修改后回导）
    tables.append({"title": "年假缺口清单",
                   "headers": ["人员", "当前年假天数", "预计休息天数", "应休天数", "缺口天数", "建议处理"],
                   "rows": [[a["name"], a["annual_leave"], a["expected_rest"], a["required_rest"],
                             a["gap"], a["suggest"]] for a in result["alerts"]],
                   "widths": {6: 40}})

    # 7 参数配置
    params = result["meta"]["params"]
    tables.append({"title": "参数配置", "headers": ["参数", "取值"],
                   "rows": [[k, str(v)] for k, v in params.items()],
                   "widths": {1: 36, 2: 22}})

    # 8 违规清单
    tables.append({"title": "违规校验", "headers": ["类型", "人员", "日期", "说明"],
                   "rows": [[v["type"], name_by_code.get(v["staff"], v["staff"]), v["day"], v["detail"]]
                            for v in result["violations"]]})

    # 8.1 请假口径说明（KPI / 统计 / 导出同一口径，避免人工核对歧义）
    tables.append({"title": "请假口径说明",
                   "headers": ["项目", "口径"],
                   "rows": [["请假日是否排班", "不排班：请假日一律按「不在岗」处理，不进入可工作额度"],
                            ["请假缺口处理", "缺口原因单列「当日请假（不在岗）」，不作为可调剂劳力"],
                            ["可释放超休", "请假造成的缺班不计入「真超休可释放」，不虚增可释放天数"],
                            ["年假请假", "按请假天数扣减本人年假额度（annual_leave_days），结余同步减少"],
                            ["病假 / 事假", "不扣年假额度，但计入实休天数，因此本月休天数与结余随之变化"],
                            ["实休天数", "实休天数 = 区间天数 - 工作天数，包含所有请假天数"]],
                   "widths": {1: 18, 2: 70}})

    # 9 年度日历（含节日归组与节日第几天，便于核对导入结果）
    tables.append({"title": "年度日历",
                   "headers": ["日期", "星期", "日期类型", "名称", "节日归组", "节日第几天", "节日共几天"],
                   "rows": [[d["day"], d.get("weekday") or "", d.get("day_type_name") or "",
                             d.get("note") or "", d.get("holiday_key") or "",
                             d.get("holiday_seq") or "", d.get("holiday_total") or ""]
                            for d in result["daily"]],
                   "widths": {1: 12, 4: 18, 5: 16}})

    # 10 节假日岗位规则
    rules = (result.get("meta") or {}).get("holiday_rules") or []
    tables.append({"title": "节假日岗位规则",
                   "headers": ["节日", "模块", "岗位", "规则范围", "人数", "备注"],
                   "rows": [[r.get("holiday_key") or "", r.get("module") or "",
                             r.get("post_name") or r.get("post_code") or "",
                             day_scope_text(r.get("day_scope")),
                             r.get("staff_count"), r.get("note") or ""] for r in rules],
                   "widths": {1: 16, 3: 16, 4: 26, 6: 30}})

    return [{**{"sub_headers": None, "widths": None}, **t} for t in tables]


def export_result(result: dict, filename: str = "") -> str:
    """导出模拟排班结果：排班表 / 个人休息统计 / 岗位缺口 / 参数配置 / 年假缺口。"""
    os.makedirs(EXPORT_DIR, exist_ok=True)
    stamp = result["meta"]["generated_at"].replace(":", "").replace("-", "").replace(" ", "_")
    filename = filename or f"雨花排班试算_{result['meta']['start']}_{result['meta']['end']}_{stamp}.xlsx"
    path = os.path.join(EXPORT_DIR, filename)
    if not HAS_OPENPYXL:
        return _export_result_csv(result, path.replace(".xlsx", ""))

    wb = Workbook()
    wb.remove(wb.active)

    for t in _result_tables(result):
        ws = _sheet(wb, t["title"], t["headers"], t["rows"], t["widths"], t["sub_headers"])
        if t["title"] != "排班表":
            continue
        # 排班表：双行表头（日期 / 星期），并按日期类型给日期列浅色底
        ws.row_dimensions[1].height = 22
        ws.row_dimensions[2].height = 18
        ws.freeze_panes = "D3"
        for idx, dtype in enumerate(t["day_types"]):
            color = DAY_TYPE_FILL.get(dtype)
            if not color:
                continue
            for r in (1, 2):
                ws.cell(row=r, column=t.get("fixed_cols", 6) + idx + 1).fill = PatternFill(
                    "solid", fgColor=color)

    wb.save(path)
    return path


def export_staff_template(staff: list[dict], path: str, basis: dict | None = None) -> str:
    """导出人员信息表。

    「年假天数」仍为档案里的年假总额（可改），紧随其后补「已扣年假 / 剩余年假」两列，
    与页面、正式排班明细同源（取数口径见 store.annual_leave_usage）。
    """
    os.makedirs(EXPORT_DIR, exist_ok=True)
    headers = ["工号", "姓名", "资质", "来源", "年假天数", "已扣年假", "剩余年假",
               "入职日期", "离职日期", "可上班星期", "法定节假日", "归属模块", "胜任岗位"]
    rows = []
    for s in staff:
        total = max(0, int(s.get("annual_leave_days") or 0))
        used = int(s.get("annual_leave_used") or 0)
        left = s.get("annual_leave_remaining")
        left = total if left is None else int(left)
        rows.append([s["code"], s["name"], s["title"], "第三方" if s["is_third_party"] else "本院",
                     total, used, left,
                     s["hire_date"], s["leave_date"],
                     work_weekdays_text(s.get("work_weekdays")),
                     "休息" if (s.get("holiday_off") or 0) else "可排",
                     ",".join(s["modules"]), ",".join(s["posts"])])
    if not HAS_OPENPYXL:
        return _export_csv({"人员信息": [dict(zip(headers, r)) for r in rows]},
                           path.replace(".xlsx", ""))
    wb = Workbook()
    ws = wb.active
    ws.title = "人员信息"
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        ws.cell(row=1, column=c).font = Font(bold=True)
        ws.cell(row=1, column=c).fill = HEAD_FILL
    for r in rows:
        ws.append(r)
    for i, w in enumerate([12, 12, 14, 8, 10, 10, 10, 14, 14, 16, 12, 14, 40], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    # 附口径说明页，便于核对「剩余年假」跟的是哪一版正式排班
    basis = basis or {}
    if basis:
        ws2 = wb.create_sheet("年假口径说明")
        ws2.append(["项目", "取值"])
        for c in (1, 2):
            ws2.cell(row=1, column=c).font = Font(bold=True)
            ws2.cell(row=1, column=c).fill = HEAD_FILL
        ws2.append(["年假天数", "人员档案中的年假总额，本表不改写为扣减后的数值"])
        ws2.append(["已扣年假", "最近一次已发布正式排班中该人『年假』类型请假的天数"])
        ws2.append(["剩余年假", "年假天数 − 已扣年假（不足 0 按 0 计）"])
        ws2.append(["基准版本", ("#%s %s" % (basis.get("run_id"), basis.get("title") or ""))
            if basis.get("run_id") else "暂无已发布正式排班"])
        ws2.append(["取数说明", basis.get("source_text") or ""])
        ws2.append(["合计", "已扣 %s 天 / 剩余 %s 天" % (
            basis.get("used_total", 0), basis.get("remaining_total", 0))])
        ws2.column_dimensions["A"].width = 12
        ws2.column_dimensions["B"].width = 72
    wb.save(path)
    return path


LEAVE_HEADERS = ["工号", "姓名", "请假类型", "开始日期", "结束日期", "天数", "状态", "备注"]


def export_leaves(rows: list[dict], path: str) -> str:
    """导出请假登记表（全量，含已作废记录，便于核对）。"""
    os.makedirs(EXPORT_DIR, exist_ok=True)
    body = [[r.get("staff_code") or "", r.get("staff_name") or "",
             r.get("leave_type_name") or r.get("leave_type") or "",
             r.get("start_date") or "", r.get("end_date") or "",
             r.get("days") or 0,
             "有效" if (r.get("status") or "active") == "active" else "已作废",
             r.get("note") or ""] for r in rows]
    if not HAS_OPENPYXL:
        return _export_csv({"请假登记": [dict(zip(LEAVE_HEADERS, b)) for b in body]},
                           path.replace(".xlsx", ""))
    wb = Workbook()
    ws = wb.active
    ws.title = "请假登记"
    ws.append(LEAVE_HEADERS)
    for c in range(1, len(LEAVE_HEADERS) + 1):
        ws.cell(row=1, column=c).font = Font(bold=True)
        ws.cell(row=1, column=c).fill = HEAD_FILL
    for b in body:
        ws.append(b)
    for i, w in enumerate([12, 12, 10, 14, 14, 8, 10, 40], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    wb.save(path)
    return path


def export_leaves_template(staff: list[dict], path: str) -> str:
    """请假登记导入模板：首行为表头，第二条为示例行（导入前请删除示例行）。"""
    os.makedirs(EXPORT_DIR, exist_ok=True)
    sample = [["", "", "", "", "", "", "", ""]]
    if staff:
        s0 = staff[0]
        sample = [[s0["code"], s0.get("name") or "", "年假", "2027-03-01", "2027-03-03",
                   "", "有效", "示例行：请删除后再导入"]]
    tip = [["填写说明", "请假类型可填 年假 / 病假 / 事假（或 annual / sick / personal）",
            "", "", "", "", "", ""],
           ["", "日期格式 YYYY-MM-DD；跨月跨年同一类型请拆成多条分别登记", "", "", "", "", "", ""],
           ["", "病假、事假不扣年假额度，但计入实休天数；年假请假扣减本人年假额度", "", "", "", "", "", ""]]
    rows = sample + tip
    if not HAS_OPENPYXL:
        return _export_csv({"请假登记导入模板": [dict(zip(LEAVE_HEADERS, r)) for r in rows]},
                           path.replace(".xlsx", ""))
    wb = Workbook()
    ws = wb.active
    ws.title = "请假登记导入模板"
    ws.append(LEAVE_HEADERS)
    for c in range(1, len(LEAVE_HEADERS) + 1):
        ws.cell(row=1, column=c).font = Font(bold=True)
        ws.cell(row=1, column=c).fill = HEAD_FILL
    for r in rows:
        ws.append(r)
    for i, w in enumerate([12, 12, 10, 14, 14, 8, 10, 40], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    wb.save(path)
    return path


CAL_TEMPLATE_HEADERS = ["日期", "名称", "类型", "填写说明"]


def _cal_template_payload(year: int) -> list[list]:
    from .calendar_util import calendar_template_rows
    tips = {
        "holiday": "法定节假日 / 休息日，留空则按名称自动归组并计算节日第几天",
        "adjusted": "调休上班日，类型写 adjusted",
    }
    out = []
    for r in calendar_template_rows(int(year), True):
        kind = r[2]
        out.append([r[0], r[1], kind, tips.get(kind, "")])
    out.append(["", "", "", "日期支持 2027-10-01 或 2027-10-01~2027-10-07 区间写法；类型可省略"])
    return out


def export_calendar_template(year: int, path: str) -> str:
    """导出年度日历导入模板（xlsx；无 openpyxl 时降级 CSV）。"""
    os.makedirs(os.path.dirname(path) or EXPORT_DIR, exist_ok=True)
    payload = _cal_template_payload(year)
    if not HAS_OPENPYXL:
        base = path[:-5] if path.lower().endswith(".xlsx") else path
        return export_calendar_template_csv(year, base + ".csv")
    wb = Workbook()
    ws = wb.active
    ws.title = "日历导入"
    ws.append(CAL_TEMPLATE_HEADERS)
    for c in range(1, len(CAL_TEMPLATE_HEADERS) + 1):
        ws.cell(row=1, column=c).font = Font(bold=True)
        ws.cell(row=1, column=c).fill = HEAD_FILL
        ws.cell(row=1, column=c).alignment = Alignment(horizontal="center")
    for r in payload:
        ws.append(r)
    for i, w in enumerate([22, 14, 12, 56], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    wb.save(path)
    return path


def export_calendar_template_csv(year: int, path: str) -> str:
    os.makedirs(os.path.dirname(path) or EXPORT_DIR, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(CAL_TEMPLATE_HEADERS)
        for r in _cal_template_payload(year):
            w.writerow(r)
    return path


def _export_result_csv(result: dict, base: str) -> list:
    """无 openpyxl 时的降级导出：与 xlsx 同分表、同表头、同列序，每表一个 CSV 文件。"""
    os.makedirs(EXPORT_DIR, exist_ok=True)
    paths = []
    for t in _result_tables(result):
        p = f"{base}_{t['title']}.csv"
        with open(p, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(t["headers"])
            if t["sub_headers"]:
                w.writerow(t["sub_headers"])
            for r in t["rows"]:
                w.writerow(r)
        paths.append(p)
    return paths[0] if paths else ""


def _export_csv(payload: dict, base: str) -> str:
    os.makedirs(EXPORT_DIR, exist_ok=True)
    paths = []
    for name, rows in payload.items():
        p = f"{base}_{name}.csv"
        with open(p, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            if rows and isinstance(rows[0], dict):
                w.writerow(list(rows[0].keys()))
                for r in rows:
                    w.writerow(list(r.values()))
        paths.append(p)
    return paths[0] if paths else ""
