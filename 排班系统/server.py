"""雨花药房自动排班系统 · 单机版服务端（Python 标准库，零第三方依赖）

启动：python server.py [--port 8765] [--host 127.0.0.1]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import store, engine, exporting
from app import leaves as leave_util                     # noqa: E402
from app.model import APP_NAME, APP_VERSION, MODULES, POSTS, POST_INDEX   # noqa: E402
from app.calendar_util import (parse_calendar_rows, parse_calendar_text,   # noqa: E402
                               calendar_template_rows, CALENDAR_TEMPLATE_HEADER,
                               day_scope_text, parse_day_scope)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
EXPORT_DIR = os.path.join(BASE_DIR, "exports")

_lock = threading.Lock()
store.init_module_posts()
_sim_cache: dict[str, dict] = {}
_sim_order: list[str] = []
_sim_seq = 0


def _run_daily(run: dict) -> list[dict]:
    """版本区间的逐日序列（日号 / 星期 / 日期类型）。
    正式排班「版本明细」矩阵与模拟排班矩阵共用同一套表头渲染，需要这份日历骨架。"""
    start = dt.date.fromisoformat(run["start"])
    end = dt.date.fromisoformat(run["end"])
    cal: dict[str, dict] = {}
    for y in sorted({start.year, end.year}):
        cal.update(store.get_calendar(y))
    out, d = [], start
    while d <= end:
        key = d.isoformat()
        c = cal.get(key) or {}
        out.append({"day": key, "weekday": c.get("weekday") or "", "type": c.get("type") or ""})
        d += dt.timedelta(days=1)
    return out


def _run_staff_stats(run: dict, items: list[dict], daily: list[dict]) -> tuple[list[dict], bool]:
    """版本的人员统计。优先取发布时写入 schedule_runs.summary 的 staff_stats 快照
    （与模拟排班、导出同一份「年假 / 本月休 = 实休-应休 / 结余 = 年假-本月休」口径）；
    仅对改造前发布、没有快照的历史版本，才按当前人员档案与参数补算，并返回 calculated=True。"""
    snap = (run.get("summary") or {}).get("staff_stats") or []
    if snap:
        return snap, False
    params = store.get_params()
    dept = set(run.get("dept_codes") or [])
    total = len(daily)
    rest_in_range = sum(1 for x in daily if x.get("type") in (engine.WEEKEND, engine.HOLIDAY))
    start = dt.date.fromisoformat(run["start"])
    end = dt.date.fromisoformat(run["end"])
    work: dict[str, int] = {}
    for a in items:
        work[a["staff_code"]] = work.get(a["staff_code"], 0) + 1
    out = []
    for s in store.get_staff():
        if not s.get("active", 1):
            continue
        if dept and not (set(s.get("modules") or []) & dept):
            continue
        person = dict(s)
        person["_year"] = start.year
        req, _prorated, on_days = engine.required_rest_days(
            person, total, params, rest_in_range, start, end)
        if on_days <= 0:
            continue
        done = work.get(s["code"], 0)
        rest = total - done
        annual = int(s.get("annual_leave_days") or 0)
        out.append({"code": s["code"], "name": s.get("name") or s["code"],
                    "annual_leave": annual, "required_rest": req, "work_days": done,
                    "rest_days": rest, "month_rest_days": rest - req,
                    "balance_days": annual - (rest - req)})
    return out, True


def _staff_with_annual(staff: list[dict] | None = None) -> tuple[list[dict], dict]:
    """人员信息补「剩余年假」只读字段（口径唯一来源：store.annual_leave_usage）。

    「年假天数」annual_leave_days 是档案里的年假总额，原样保留、仍可编辑；
    这里只在旁边追加 annual_leave_used / annual_leave_remaining / annual_leave_over
    三个展示字段，返回 (补好的人员列表, 取数依据 basis)。
    """
    staff = store.get_staff() if staff is None else staff
    try:
        usage = store.annual_leave_usage(staff)
    except Exception:
        traceback.print_exc()
        usage = {"basis": {"source": "none", "source_text": "剩余年假取数失败，按年假天数显示"},
                 "by_code": {}}
    by = usage.get("by_code") or {}
    out = []
    for s in staff:
        d = dict(s)
        u = by.get(str(s.get("code"))) or {}
        total = max(0, int(s.get("annual_leave_days") or 0))
        d["annual_leave_used"] = int(u.get("used") or 0)
        d["annual_leave_remaining"] = int(u.get("remaining", total))
        d["annual_leave_over"] = int(u.get("over") or 0)
        out.append(d)
    return out, (usage.get("basis") or {})


MIME = {
    ".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv; charset=utf-8",
}


def _upload_rows(filename: str, data: bytes) -> tuple[list, list[str]]:
    """把上传的 Excel / CSV 文件转成二维行，供日历解析复用。"""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")) or data[:2] == b"PK":
        try:
            from openpyxl import load_workbook
        except Exception:
            return [], ["当前环境缺少 openpyxl，无法解析 Excel，请改用 CSV 或粘贴导入"]
        import io
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as e:
            return [], [f"Excel 文件无法读取：{e}"]
        try:
            ws = wb[wb.sheetnames[0]]
            rows = []
            for row in ws.iter_rows(values_only=True):
                rows.append(["" if c is None else
                             (c.strftime("%Y-%m-%d") if hasattr(c, "strftime") else str(c))
                             for c in row])
        finally:
            wb.close()
        return rows, []
    text = ""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            text = data.decode(enc)
            break
        except Exception:
            continue
    if not text:
        return [], ["文件编码无法识别，请另存为 UTF-8 或 CSV 后重试"]
    return [ln for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")], []


class Handler(BaseHTTPRequestHandler):
    server_version = f"YuhuaScheduler/{APP_VERSION}"

    # ------------------------------------------------------------ helpers
    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8",
              extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, data, code: int = 200):
        self._send(code, json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"))

    def _err(self, msg: str, code: int = 400):
        self._json({"ok": False, "error": msg}, code)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        self._raw = b""
        if not n:
            return {}
        self._raw = self.rfile.read(n)
        try:
            return json.loads(self._raw.decode("utf-8"))
        except Exception:
            return {}

    def _multipart_file(self) -> tuple[str, bytes]:
        """从 multipart/form-data 请求体中取出第一个上传文件（文件名, 内容）。"""
        ctype = self.headers.get("Content-Type") or ""
        m = re.search(r'boundary="?([^";]+)"?', ctype)
        raw = getattr(self, "_raw", b"") or b""
        if not m or not raw or "multipart/form-data" not in ctype:
            return "", b""
        boundary = b"--" + m.group(1).strip().encode("utf-8", "ignore")
        for part in raw.split(boundary):
            if b"Content-Disposition" not in part or b"filename" not in part:
                continue
            head, _, data = part.partition(b"\r\n\r\n")
            fn = re.search(rb'filename="([^"]*)"', head)
            if not fn:
                continue
            if data.endswith(b"\r\n"):
                data = data[:-2]
            return fn.group(1).decode("utf-8", "ignore"), data
        return "", b""

    def _form_field(self, name: str) -> str:
        """取 multipart 中的普通文本字段。"""
        ctype = self.headers.get("Content-Type") or ""
        m = re.search(r'boundary="?([^";]+)"?', ctype)
        raw = getattr(self, "_raw", b"") or b""
        if not m or not raw:
            return ""
        boundary = b"--" + m.group(1).strip().encode("utf-8", "ignore")
        for part in raw.split(boundary):
            if b"Content-Disposition" not in part:
                continue
            head, _, data = part.partition(b"\r\n\r\n")
            if b"filename" in head:
                continue
            fm = re.search(rb'name="([^"]*)"', head)
            if fm and fm.group(1).decode("utf-8", "ignore") == name:
                return data.rstrip(b"\r\n").decode("utf-8", "ignore")
        return ""

    def log_message(self, fmt, *args):                       # 静音，避免刷屏
        pass

    # ------------------------------------------------------------ routing
    def do_GET(self):
        try:
            self._route_get()
        except Exception:
            traceback.print_exc()
            self._err("服务器内部错误：" + traceback.format_exc(limit=1), 500)

    def do_POST(self):
        try:
            self._route_post()
        except KeyError as e:
            self._err(f"未找到对象：{e}", 404)
        except ValueError as e:
            self._err(str(e), 400)
        except Exception:
            traceback.print_exc()
            self._err("服务器内部错误：" + traceback.format_exc(limit=1), 500)

    def _route_get(self):
        _np = urlparse(self.path).path
        _mp = re.match(r"^/api/modules/([A-Za-z0-9_]+)/posts$", _np)
        if _mp:
            _code = _mp.group(1).upper()
            _rows = store.get_module_posts(_code)
            return self._json({"ok": True, "module": _code, "posts": _rows,
                               "count": len(_rows),
                               "versions": store.get_module_post_versions(_code, 5)})
        u = urlparse(self.path)
        p = u.path
        q = parse_qs(u.query)

        if p in ("/", "/index.html"):
            return self._file(os.path.join(STATIC_DIR, "index.html"))
        if p.startswith("/static/"):
            return self._file(os.path.join(STATIC_DIR, p[len("/static/"):].lstrip("/")))
        if p.startswith("/exports/"):
            return self._file(os.path.join(EXPORT_DIR, unquote(p[len("/exports/"):])), download=True)

        if p == "/api/health":
            return self._json({"ok": True, "app": APP_NAME, "version": APP_VERSION})
        if p == "/api/bootstrap":
            mods = store.get_modules()
            staff, annual_basis = _staff_with_annual(store.get_staff())
            return self._json({
                "ok": True, "app": APP_NAME, "version": APP_VERSION,
                "params": store.get_params_detail(),
                "modules": mods,
                "staff": staff,
                # 剩余年假取数依据（基准版本、来源），供页面显示「跟随哪一版」的提示
                "annual_leave_basis": annual_basis,
                "counts": {
                    "staff_total": len(staff),
                    "staff_active": sum(1 for s in staff if s["active"]),
                    "rolling": sum(1 for s in staff if set(s["modules"]) & {"MZ", "ZY"}),
                    "modules_enabled": sum(1 for m in mods if m["enabled"]),
                },
                "leaves": store.get_leaves(status=""),
                "leave_types": [{"code": c, "name": n} for c, n in leave_util.LEAVE_TYPES],
                "posts": (_pm := store.posts_map()),
                "post_index": {p["code"]: {**p, "module": mm} for mm, lst in _pm.items() for p in lst},
                "post_count": sum(len(v) for v in _pm.values()),
            })
        if p == "/api/params":
            return self._json({"ok": True, "items": store.get_params_detail()})
        if p == "/api/params/versions":
            return self._json({"ok": True, "items": store.get_param_versions()})
        if p == "/api/modules":
            return self._json({"ok": True, "items": store.get_modules()})
        if p == "/api/staff":
            _st, _basis = _staff_with_annual(store.get_staff())
            return self._json({"ok": True, "items": _st, "annual_leave_basis": _basis})
        if p == "/api/calendar":
            years = store.calendar_years()
            raw_year = (q.get("year") or [""])[0].strip()
            try:
                year = int(raw_year) if raw_year else (years[-1] if years else 2027)
            except ValueError:
                return self._err("年份格式不正确", 400)
            cal = store.get_calendar(year)
            return self._json({
                "ok": True, "year": year, "items": list(cal.values()),
                "entries": store.get_calendar_entries(year),
                "years": years,
                "has_calendar": year in years,
                "rules": store.get_holiday_rules(year),
                "template_header": list(CALENDAR_TEMPLATE_HEADER),
                "template_rows": [list(r) for r in calendar_template_rows(year, True)],
            })
        if p == "/api/calendar/template":
            import urllib.parse
            years = store.calendar_years()
            raw_year = (q.get("year") or [""])[0].strip()
            year = int(raw_year) if raw_year.isdigit() else (years[-1] if years else 2027)
            fmt = ((q.get("fmt") or ["xlsx"])[0] or "xlsx").lower()
            os.makedirs(EXPORT_DIR, exist_ok=True)
            if fmt == "csv":
                path = os.path.join(EXPORT_DIR, f"排班日历导入模板_{year}.csv")
                exporting.export_calendar_template_csv(year, path)
            else:
                path = os.path.join(EXPORT_DIR, f"排班日历导入模板_{year}.xlsx")
                exporting.export_calendar_template(year, path)
            store.log("导出", "排班日历导入模板", os.path.basename(path))
            return self._json({"ok": True, "year": year,
                               "url": "/exports/" + urllib.parse.quote(os.path.basename(path)),
                               "path": path})
        if p == "/api/holiday-rules":
            years = store.calendar_years()
            raw_year = (q.get("year") or [""])[0].strip()
            year = int(raw_year) if raw_year.isdigit() else (years[-1] if years else 2027)
            return self._json({"ok": True, "year": year, "items": store.get_holiday_rules(year)})
        if p == "/api/leaves":
            year = (q.get("year") or [""])[0].strip()
            rows = store.get_leaves(
                staff_code=(q.get("staff_code") or [""])[0].strip(),
                start=(q.get("start") or [""])[0].strip(),
                end=(q.get("end") or [""])[0].strip(),
                status=(q.get("status") or ["active"])[0].strip(),
                year=int(year) if year.isdigit() else None)
            return self._json({"ok": True, "items": rows, "count": len(rows),
                               "types": [{"code": c, "name": n} for c, n in leave_util.LEAVE_TYPES]})
        if p == "/api/leaves/export":
            import urllib.parse
            rows = store.get_leaves(status="")
            os.makedirs(EXPORT_DIR, exist_ok=True)
            path = os.path.join(EXPORT_DIR, "请假登记表.xlsx")
            exporting.export_leaves(rows, path)
            store.log("导出", "请假登记表", os.path.basename(path))
            return self._json({"ok": True, "url": "/exports/" + urllib.parse.quote(os.path.basename(path)),
                               "path": path})
        if p == "/api/leaves/template":
            import urllib.parse
            os.makedirs(EXPORT_DIR, exist_ok=True)
            path = os.path.join(EXPORT_DIR, "请假登记导入模板.xlsx")
            exporting.export_leaves_template(store.get_staff(), path)
            store.log("导出", "请假登记导入模板", os.path.basename(path))
            return self._json({"ok": True, "url": "/exports/" + urllib.parse.quote(os.path.basename(path)),
                               "path": path})
        if p == "/api/runs":
            return self._json({"ok": True, "items": store.list_runs()})
        if p.startswith("/api/runs/"):
            rid = int(p.rsplit("/", 1)[1])
            run = store.get_run(rid)
            items = store.get_assignments(rid)
            daily = _run_daily(run)
            stats, calculated = _run_staff_stats(run, items, daily)
            # 发布时的完整快照（请假口径）：有快照即用快照，保证历史版本口径可追溯、可读
            snap = store.get_run_snapshot(rid)
            snap_meta = (snap.get("meta") or {}) if snap else {}
            if snap.get("daily"):
                daily = snap["daily"]
            if snap.get("staff_stats"):
                stats, calculated = snap["staff_stats"], False
            run_info = {k: v for k, v in run.items() if k != "summary"}
            # 请假口径（唯一定义见 app/leaves.py）：明细页矩阵与模拟排班、导出显示同一份「年假/病假/事假」
            # 优先用发布时快照；老版本无快照请假记录时，按版本区间内的当前有效请假登记补算
            leaves = snap_meta.get("leaves") or (run.get("summary") or {}).get("leaves") or []
            leave_summary = snap_meta.get("leave_summary") or {}
            leaves_from = "snapshot" if leaves else "none"
            if not leaves:
                idx = leave_util.build_index(
                    store.get_leaves(start=run["start"], end=run["end"]),
                    run["start"], run["end"])
                leaves = idx["detail"]
                if leaves:
                    leaves_from = "current"
                    leave_summary = dict(idx["totals"])
            return self._json({"ok": True, "items": items, "run": run_info, "daily": daily,
                               "staff_stats": stats, "stats_calculated": calculated,
                               "snapshot": bool(snap),
                               "leaves": leaves,
                               "leave_summary": leave_summary,
                               "leaves_from": leaves_from})
        if p == "/api/audit":
            return self._json({"ok": True, "items": store.get_audit()})
        if p == "/api/simulate/result":
            sid = (q.get("id") or [""])[0]
            with _lock:
                res = _sim_cache.get(sid)
            if not res:
                return self._err("模拟结果已过期，请重新模拟", 404)
            return self._json({"ok": True, "result": res})
        return self._err("接口不存在", 404)

    def _route_post(self):
        _np = urlparse(self.path).path
        _mp = re.match(r"^/api/modules/([A-Za-z0-9_]+)/posts$", _np)
        if _mp:
            _code = _mp.group(1).upper()
            _bd = self._body() or {}
            try:
                _rows = store.save_module_posts(_code, _bd.get("posts") or [],
                                                _bd.get("operator") or "admin",
                                                _bd.get("reason") or "岗位配置维护")
            except ValueError as _e:
                return self._err(str(_e), 400)
            _sim_cache.clear()
            _sim_order.clear()
            return self._json({"ok": True, "module": _code, "posts": _rows,
                               "count": len(_rows),
                               "msg": "岗位配置已保存，模拟排班需重新计算"})
        u = urlparse(self.path)
        p = u.path
        body = self._body()

        # ---------- 正式排班版本作废（需二次确认 + 留痕，仅改状态不删数据）
        if p.startswith("/api/runs/") and p.endswith("/void"):
            rid = int(p.split("/")[3])
            if body.get("confirm") is not True:
                return self._err("版本作废需二次确认（confirm=true）", 428)
            res = store.void_run(rid, body.get("operator", "admin"), body.get("reason", ""))
            return self._json({"ok": True, "change": res})

        # ---------- 参数修改（需二次确认 + 留痕）
        if p.startswith("/api/params/"):
            key = p.rsplit("/", 1)[1]
            if body.get("confirm") is not True:
                return self._err("参数修改需二次确认（confirm=true）", 428)
            res = store.set_param(key, body.get("value"),
                                  body.get("operator", "admin"), body.get("reason", ""))
            return self._json({"ok": True, "change": res})

        # ---------- 药房岗位信息
        if p.startswith("/api/modules/"):
            code = p.rsplit("/", 1)[1]
            if body.get("confirm") is not True:
                return self._err("模块启停需二次确认（confirm=true）", 428)
            res = store.set_module_enabled(code, bool(body.get("enabled")),
                                           body.get("operator", "admin"))
            return self._json({"ok": True, "change": res})

        # ---------- 人员信息（新增 / 删除 / 全字段更新）
        if p == "/api/staff":
            res = store.add_staff(body, body.get("operator", "admin"))
            _sim_cache.clear()
            _sim_order.clear()
            return self._json({"ok": True, **res})
        if p.startswith("/api/staff/") and p.endswith("/delete"):
            sid = int(p.split("/")[3])
            res = store.delete_staff(sid, body.get("operator", "admin"))
            _sim_cache.clear()
            _sim_order.clear()
            return self._json({"ok": True, **res})
        if p.startswith("/api/staff/"):
            sid = int(p.rsplit("/", 1)[1])
            res = store.update_staff(sid, body, body.get("operator", "admin"))
            _sim_cache.clear()
            _sim_order.clear()
            return self._json({"ok": True, **res})

        # ---------- 节假日日历导入（老接口：逐条追加）
        if p == "/api/calendar":
            n = store.set_calendar(body.get("entries") or [])
            _sim_cache.clear()
            _sim_order.clear()
            return self._json({"ok": True, "imported": n})

        # ---------- 年度日历：解析预览（粘贴 CSV / Excel 文本）
        if p == "/api/calendar/parse":
            try:
                year = int(body.get("year") or 0)
            except (TypeError, ValueError):
                return self._err("年份格式不正确", 400)
            if not (2000 <= year <= 2100):
                return self._err("请先选择年份（2000—2100）", 400)
            if body.get("rows"):
                res = parse_calendar_rows(body.get("rows"), year)
            else:
                res = parse_calendar_text(body.get("text") or "", year)
            return self._json({"ok": True, "year": year, "entries": res["entries"],
                               "errors": res["errors"], "count": len(res["entries"])})

        # ---------- 年度日历：文件上传解析（Excel / CSV）
        if p == "/api/calendar/upload":
            fname, data = self._multipart_file()
            if not fname and not data:
                return self._err("未收到上传文件", 400)
            raw_year = (self._form_field("year") or "").strip()
            try:
                year = int(raw_year)
            except (TypeError, ValueError):
                return self._err("请先选择年份", 400)
            if not (2000 <= year <= 2100):
                return self._err("年份超出范围", 400)
            rows, errs = _upload_rows(fname, data)
            if errs:
                return self._err("；".join(errs), 400)
            res = parse_calendar_rows(rows, year)
            return self._json({"ok": True, "year": year, "filename": fname,
                               "entries": res["entries"],
                               "errors": errs + res["errors"],
                               "count": len(res["entries"])})

        # ---------- 年度日历：整年替换入库（需二次确认）
        if p == "/api/calendar/replace":
            if body.get("confirm") is not True:
                return self._err("日历整年替换需二次确认（confirm=true）", 428)
            try:
                year = int(body.get("year") or 0)
            except (TypeError, ValueError):
                return self._err("年份格式不正确", 400)
            if not (2000 <= year <= 2100):
                return self._err("年份超出范围", 400)
            entries = body.get("entries") or []
            if not entries:
                return self._err("没有可导入的日历数据", 400)
            res = store.replace_calendar(year, entries, body.get("operator", "admin"),
                                         body.get("reason") or "日历导入")
            _sim_cache.clear()
            _sim_order.clear()
            return self._json({"ok": True, **res, "msg": "日历已导入，模拟排班需重新计算"})

        # ---------- 节假日岗位规则：新增 / 修改
        if p == "/api/holiday-rules":
            res = store.save_holiday_rule(body, body.get("operator", "admin"))
            _sim_cache.clear()
            _sim_order.clear()
            year = int(body.get("year") or 0)
            return self._json({"ok": True, **res, "items": store.get_holiday_rules(year)})

        # ---------- 节假日岗位规则：整年覆盖导入
        if p == "/api/holiday-rules/import":
            if body.get("confirm") is not True:
                return self._err("规则整年导入需二次确认（confirm=true）", 428)
            try:
                year = int(body.get("year") or 0)
            except (TypeError, ValueError):
                return self._err("年份格式不正确", 400)
            rows = body.get("rules") or []
            res = store.replace_holiday_rules(year, rows, body.get("operator", "admin"))
            _sim_cache.clear()
            _sim_order.clear()
            return self._json({"ok": True, **res, "items": store.get_holiday_rules(year)})

        # ---------- 节假日岗位规则：删除
        if re.match(r"^/api/holiday-rules/\d+/delete$", p):
            rid = int(p.split("/")[3])
            res = store.delete_holiday_rule(rid, body.get("operator", "admin"))
            _sim_cache.clear()
            _sim_order.clear()
            return self._json({"ok": True, **res})

        # ---------- 模拟排班
        if p == "/api/simulate":
            return self._simulate(body)

        # ---------- 模拟排班：人工补位（D2）重算
        if p.startswith("/api/simulate/") and p.endswith("/assign"):
            sid = p[len("/api/simulate/"):-len("/assign")].strip("/")
            return self._manual_assign(body, sid)

        # ---------- 转正式排班
        if p == "/api/publish":
            if body.get("confirm") is not True:
                return self._err("转正式排班需二次确认（confirm=true）", 428)
            sid = body.get("sim_id", "")
            with _lock:
                res = _sim_cache.get(sid)
            if not res:
                return self._err("模拟结果已过期，请重新模拟后再发布", 404)
            title = body.get("title") or f"正式排班 {res['meta']['start']}~{res['meta']['end']}"
            rid = store.publish_run(res, title, body.get("operator", "admin"))
            return self._json({"ok": True, "run_id": rid, "title": title})

        # ---------- 导出
        # ---------- 请假登记（方案四）：新增 / 修改 / 作废 / 批量导入
        if p == "/api/leaves":
            rec = store.add_leave(body, body.get("operator") or "admin")
            _sim_cache.clear(); _sim_order.clear()
            return self._json({"ok": True, "item": rec, "msg": "请假登记已保存，模拟与正式排班将按新口径生效"})
        if p == "/api/leaves/update":
            rec = store.update_leave(int(body.get("id") or 0), body, body.get("operator") or "admin")
            _sim_cache.clear(); _sim_order.clear()
            return self._json({"ok": True, "item": rec, "msg": "请假记录已修改"})
        if p == "/api/leaves/void":
            rec = store.set_leave_status(int(body.get("id") or 0),
                                         body.get("status") or "void",
                                         body.get("operator") or "admin")
            _sim_cache.clear(); _sim_order.clear()
            return self._json({"ok": True, "item": rec, "msg": "请假记录状态已更新"})
        if p == "/api/leaves/import":
            fname, data = self._multipart_file()
            if not fname and not data:
                return self._err("未收到上传文件", 400)
            rows, errs = _upload_rows(fname, data)
            if errs:
                return self._err("；".join(errs), 400)
            recs, perrs = leave_util.parse_import_rows(rows)
            if not recs:
                return self._json({"ok": False, "saved": 0, "errors": perrs,
                                   "msg": "没有可导入的请假记录"})
            res = store.import_leaves(recs, body.get("operator") or "admin",
                                      self._form_field("mode") or "append")
            _sim_cache.clear(); _sim_order.clear()
            return self._json({"ok": True, "saved": res.get("added", 0),
                               "skipped": res.get("skipped", 0),
                               "errors": list(res.get("errors") or []) + perrs,
                               "msg": "请假记录导入完成：新增 {0} 条，跳过 {1} 条".format(
                                   res.get("added", 0), res.get("skipped", 0))})

        if p == "/api/export":
            sid = body.get("sim_id", "")
            kind = body.get("type", "result")
            if kind == "staff":
                path = os.path.join(EXPORT_DIR, "人员信息表.xlsx")
                # 导出表与页面同源：剩余年假同样由 store.annual_leave_usage 取数
                _rows, _basis = _staff_with_annual(store.get_staff())
                exporting.export_staff_template(_rows, path, _basis)
                store.log("导出", "人员信息表", "%s（%s）" % (
                    os.path.basename(path), _basis.get("source_text") or ""))
                import urllib.parse
                return self._json({"ok": True, "url": "/exports/" + urllib.parse.quote(os.path.basename(path)),
                                   "path": path})
            with _lock:
                res = _sim_cache.get(sid)
            if not res:
                return self._err("模拟结果已过期，请重新模拟后再导出", 404)
            path = exporting.export_result(res)
            store.log("导出", "模拟排班试算", os.path.basename(path))
            import urllib.parse
            return self._json({"ok": True, "url": "/exports/" + urllib.parse.quote(os.path.basename(path)),
                               "path": path})

        return self._err("接口不存在", 404)

    # ------------------------------------------------------------ 业务
    def _simulate(self, body: dict):
        global _sim_seq
        # 人工补位重算：以某个已有模拟为基准，继承其区间/模块/人数/参数与已有人工补位记录
        base_id = str(body.get("base_sim_id") or "").strip()
        base_meta: dict = {}
        if base_id:
            with _lock:
                _base = _sim_cache.get(base_id)
            if not _base:
                return self._err("基础模拟结果已过期，请重新模拟后再补位", 404)
            base_meta = _base.get("meta") or {}
            body = dict(body)
            for _k in ("dept_codes", "start", "end", "headcount"):
                if not body.get(_k) and base_meta.get(_k) not in (None, "", []):
                    body[_k] = base_meta[_k]
            if not body.get("param_overrides"):
                body["param_overrides"] = base_meta.get("param_overrides") or {}
            if body.get("manual_fills") is None:
                body["manual_fills"] = list(base_meta.get("manual_fills") or [])
            # 请假条件与人工补位一并继承，避免重算时口径漂移
            if body.get("leaves") is None and base_meta.get("leave_records") is not None:
                body["leaves"] = list(base_meta.get("leave_records") or [])

        params = store.get_params()
        # 允许模拟界面直接覆盖部分参数（试算不落库）
        for k, v in (body.get("param_overrides") or {}).items():
            if k in params:
                try:
                    params[k] = type(params[k])(v) if not isinstance(params[k], bool) else bool(v)
                except Exception:
                    params[k] = v

        modules = {m["code"]: m for m in store.get_modules()}
        dept_codes = body.get("dept_codes") or [c for c, m in modules.items() if m["enabled"]]
        dept_codes = [d for d in dept_codes if modules.get(d, {}).get("enabled")]
        if not dept_codes:
            return self._err("请先启用至少一个模块（活动按钮）", 400)

        start = body.get("start") or "2027-01-01"
        end = body.get("end") or "2027-12-31"
        year = int(start[:4])
        if int(end[:4]) != year:
            return self._err("暂不支持跨年度模拟，请分年度试算", 400)
        # 参与滚班人数默认取「在岗人员总数」（staff.active=1），与前端默认值同一口径
        staff_active = store.get_staff(active_only=True)
        headcount = body.get("headcount") or len(staff_active) or 17

        # 年度日历必须已导入，否则排班结果的节假日/调休判断不可信
        cal_years = store.calendar_years()
        if year not in cal_years:
            return self._err(f"{year} 年排班日历尚未导入，请先在「排班日历」中导入年度日历", 400)

        # 请假条件（统一口径见 app/leaves.py）：显式传入优先（试算临时条件），
        # 未传则取「请假登记」库内有效记录 —— 模拟试算与正式排班同一数据源。
        _leaves_in = body.get("leaves")
        _leave_source = "request"
        if _leaves_in is None:
            _leaves_in = store.get_leaves(start=start, end=end)
            _leave_source = "db"
        leave_records = leave_util.normalize_records(_leaves_in)

        cfg = {
            "start": start, "end": end, "year": year,
            "dept_codes": dept_codes,
            "leaves": leave_records,
            "headcount": int(headcount),
            "params": params,
            "staff": staff_active,
            "calendar": store.get_calendar(year),
            "rule_index": store.holiday_rule_map(year),
        }
        manual_fills = body.get("manual_fills") or []
        result = engine.simulate(cfg, manual_fills)
        result["meta"]["param_overrides"] = body.get("param_overrides") or {}
        result["meta"]["headcount"] = int(headcount)
        result["meta"]["manual_fills"] = manual_fills
        result["meta"]["base_sim_id"] = base_id
        result["meta"]["leave_source"] = _leave_source
        result["meta"]["leave_records"] = leave_records

        with _lock:
            _sim_seq += 1
            sid = f"sim{_sim_seq:04d}"
            _sim_cache[sid] = result
            _sim_order.append(sid)
            while len(_sim_order) > 3:
                _sim_cache.pop(_sim_order.pop(0), None)
        result["meta"]["sim_id"] = sid
        store.log("模拟排班", sid,
                  f"{start}~{end} 模块={','.join(dept_codes)} 人数={headcount} "
                  f"覆盖={result['summary']['covered']}/{result['summary']['demand']} "
                  f"请假={result['summary'].get('leave_days_total', 0)}天")

        # 精简返回体：不重复传大数组中的冗余字段
        return self._json({"ok": True, "sim_id": sid, "result": result})

    def _manual_assign(self, body: dict, sid: str):
        """人工补位（D2）：把指定人员排进指定日期岗位，重算并返回新的模拟结果。"""
        if body.get("confirm") is not True:
            return self._err("人工补位需二次确认（confirm=true）", 428)
        day = str(body.get("day") or "").strip()
        post_code = str(body.get("post_code") or "").strip()
        staff_code = str(body.get("staff_code") or "").strip()
        if not (day and post_code and staff_code):
            return self._err("补位参数不完整（需 day / post_code / staff_code）", 400)
        with _lock:
            base = _sim_cache.get(sid)
        if not base:
            return self._err("模拟结果已过期，请重新模拟后再补位", 404)
        fills = [dict(x) for x in ((base.get("meta") or {}).get("manual_fills") or [])]
        fills = [x for x in fills
                 if not (x.get("day") == day and x.get("post_code") == post_code)]
        fills.append({"day": day, "post_code": post_code, "staff_code": staff_code})
        store.log("人工补位", sid, f"{day} {post_code} -> {staff_code}")
        return self._simulate({"base_sim_id": sid, "manual_fills": fills})


    # ------------------------------------------------------------ 静态文件
    def _file(self, path: str, download: bool = False):
        path = os.path.normpath(path)
        allowed = (os.path.normpath(STATIC_DIR), os.path.normpath(EXPORT_DIR))
        if not any(path.startswith(a) for a in allowed):
            return self._err("非法路径", 403)
        if not os.path.isfile(path):
            return self._err("文件不存在", 404)
        ext = os.path.splitext(path)[1].lower()
        ctype = MIME.get(ext, "application/octet-stream")
        with open(path, "rb") as f:
            data = f.read()
        extra = {}
        if download:
            extra["Content-Disposition"] = (
                "attachment; filename*=UTF-8''" + __import__("urllib.parse", fromlist=["quote"]).quote(
                    os.path.basename(path)))
        self._send(200, data, ctype, extra)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()

    store.init_db()
    os.makedirs(EXPORT_DIR, exist_ok=True)
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[{APP_NAME} v{APP_VERSION}] 服务已启动: http://{args.host}:{args.port}")
    print(f"数据目录: {store.DB_PATH}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")


if __name__ == "__main__":
    main()
