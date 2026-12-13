"""SQLite 存储层：参数（含版本留痕）、模块开关、人员、节假日日历、正式排班、操作日志"""
from __future__ import annotations

import json
import os
import sqlite3
import datetime as dt

from .model import DEFAULT_PARAMS, MODULES, build_default_staff
from .calendar_util import (
    build_year_calendar, build_holiday_groups, DEFAULT_HOLIDAYS_2027, norm_work_weekdays,
    holiday_rule_index, parse_day_scope, format_day_scope, day_scope_text, norm_day,
)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "yuhua.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS params(
  key TEXT PRIMARY KEY, name TEXT, value TEXT, value_type TEXT,
  editable INTEGER, unit TEXT, grp TEXT, note TEXT, options TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS param_versions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, name TEXT,
  old_value TEXT, new_value TEXT, operator TEXT, reason TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS modules(
  code TEXT PRIMARY KEY, name TEXT, batch TEXT, open_rule TEXT,
  enabled INTEGER DEFAULT 0, updated_at TEXT);
CREATE TABLE IF NOT EXISTS staff(
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT, title TEXT,
  is_third_party INTEGER DEFAULT 0, annual_leave_days INTEGER DEFAULT 5,
  hire_date TEXT, leave_date TEXT, modules TEXT, posts TEXT, active INTEGER DEFAULT 1,
  updated_at TEXT);
CREATE TABLE IF NOT EXISTS holidays(
  year INTEGER, day TEXT PRIMARY KEY, name TEXT, kind TEXT DEFAULT 'holiday',
  holiday_key TEXT DEFAULT '', holiday_seq INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS holiday_post_rules(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  year INTEGER, holiday_key TEXT DEFAULT '', module TEXT, post_code TEXT,
  post_name TEXT DEFAULT '', day_scope TEXT, staff_count INTEGER DEFAULT 1,
  open INTEGER DEFAULT 1, note TEXT DEFAULT '', updated_at TEXT);
CREATE TABLE IF NOT EXISTS schedule_runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, start TEXT, end TEXT,
  dept_codes TEXT, staff_count INTEGER, summary TEXT, status TEXT,
  operator TEXT, created_at TEXT, published_at TEXT);
CREATE TABLE IF NOT EXISTS assignments(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, day TEXT, module TEXT,
  post_code TEXT, post_name TEXT, shift_kind TEXT, staff_code TEXT, staff_name TEXT,
  source TEXT DEFAULT 'auto');
CREATE TABLE IF NOT EXISTS staff_leaves(
  id INTEGER PRIMARY KEY AUTOINCREMENT, staff_code TEXT, staff_name TEXT DEFAULT '',
  leave_type TEXT DEFAULT 'annual', start_date TEXT, end_date TEXT,
  days INTEGER DEFAULT 0, status TEXT DEFAULT 'active', note TEXT DEFAULT '',
  created_by TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, target TEXT, detail TEXT,
  operator TEXT, created_at TEXT);
"""


def now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect() -> sqlite3.Connection:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _migrate_columns(conn: sqlite3.Connection) -> None:
    """幂等补齐新增列（人员/岗位的可上班星期与节假日休息开关）。"""
    def has_table(name: str) -> bool:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None

    def cols(name: str) -> set:
        return {r["name"] for r in conn.execute("PRAGMA table_info(%s)" % name).fetchall()}

    if has_table("staff"):
        c = cols("staff")
        if "work_weekdays" not in c:
            conn.execute("ALTER TABLE staff ADD COLUMN work_weekdays TEXT DEFAULT ''")
        if "holiday_off" not in c:
            conn.execute("ALTER TABLE staff ADD COLUMN holiday_off INTEGER DEFAULT 0")
    if has_table("module_posts"):
        c2 = cols("module_posts")
        if "work_weekdays" not in c2:
            conn.execute("ALTER TABLE module_posts ADD COLUMN work_weekdays TEXT DEFAULT ''")
        if "holiday_off" not in c2:
            conn.execute("ALTER TABLE module_posts ADD COLUMN holiday_off INTEGER DEFAULT 0")
        if "allowed_titles" not in c2:
            conn.execute("ALTER TABLE module_posts ADD COLUMN allowed_titles TEXT DEFAULT ''")
    if has_table("schedule_runs"):
        c3 = cols("schedule_runs")
        if "snapshot" not in c3:
            conn.execute("ALTER TABLE schedule_runs ADD COLUMN snapshot TEXT DEFAULT ''")
    if has_table("holidays"):
        c3 = cols("holidays")
        if "holiday_key" not in c3:
            conn.execute("ALTER TABLE holidays ADD COLUMN holiday_key TEXT DEFAULT ''")
        if "holiday_seq" not in c3:
            conn.execute("ALTER TABLE holidays ADD COLUMN holiday_seq INTEGER DEFAULT 0")
    conn.commit()


def _backfill_holiday_keys(conn: sqlite3.Connection) -> None:
    """表新增列后，为历史日历数据回填节日归组与“第几天”。"""
    try:
        rows = conn.execute(
            "SELECT day,name,kind,holiday_key FROM holidays").fetchall()
    except sqlite3.OperationalError:
        return
    years: dict[int, dict] = {}
    for r in rows:
        day = r["day"]
        if not day or len(day) < 10:
            continue
        if str(r["kind"] or "holiday") == "adjusted":
            continue
        y = int(day[:4])
        info = years.setdefault(y, {"holidays": {}, "empty": 0})
        info["holidays"][day] = r["name"] or ""
        if not str(r["holiday_key"] or "").strip():
            info["empty"] += 1
    for y, info in years.items():
        if not info["empty"]:
            continue
        groups = build_holiday_groups(y, info["holidays"])
        for day in info["holidays"]:
            gkey, gseq, _ = groups.get(day, ("", 0, 0))
            conn.execute("UPDATE holidays SET holiday_key=?, holiday_seq=? WHERE day=?",
                         (gkey, gseq, day))


def init_db() -> None:
    conn = connect()
    conn.executescript(_SCHEMA)
    # 参数
    for p in DEFAULT_PARAMS:
        row = conn.execute("SELECT key FROM params WHERE key=?", (p["key"],)).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO params(key,name,value,value_type,editable,unit,grp,note,options,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (p["key"], p["name"], json.dumps(p["value"], ensure_ascii=False), p["type"],
                 p["editable"], p.get("unit", ""), p.get("group", ""), p.get("note", ""),
                 json.dumps(p.get("options", []), ensure_ascii=False), now()))
    # 模块
    for code, m in MODULES.items():
        row = conn.execute("SELECT code FROM modules WHERE code=?", (code,)).fetchone()
        if not row:
            conn.execute("INSERT INTO modules(code,name,batch,open_rule,enabled,updated_at)"
                         " VALUES(?,?,?,?,0,?)", (code, m["name"], m["batch"], m["open_rule"], now()))
    # 人员
    if conn.execute("SELECT COUNT(*) c FROM staff").fetchone()["c"] == 0:
        for s in build_default_staff():
            conn.execute(
                "INSERT INTO staff(code,name,title,is_third_party,annual_leave_days,hire_date,"
                "leave_date,modules,posts,active,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (s["code"], s["name"], s["title"], s["is_third_party"], s["annual_leave_days"],
                 s["hire_date"], s["leave_date"], json.dumps(s["modules"], ensure_ascii=False),
                 json.dumps(s["posts"], ensure_ascii=False), s["active"], now()))
    # 节假日（2027 模拟日历）
    if conn.execute("SELECT COUNT(*) c FROM holidays").fetchone()["c"] == 0:
        for day, name in DEFAULT_HOLIDAYS_2027:
            conn.execute("INSERT OR REPLACE INTO holidays(year,day,name,kind) VALUES(?,?,?,'holiday')",
                         (int(day[:4]), day, name))
    _migrate_columns(conn)
    _backfill_holiday_keys(conn)
    conn.commit()
    conn.close()


# ------------------------------------------------------------------ 参数
def _decode(v: str, t: str):
    try:
        val = json.loads(v)
    except Exception:
        return v
    if t == "int":
        return int(val)
    if t == "float":
        return float(val)
    if t == "bool":
        return bool(val)
    return val


def get_params() -> dict:
    conn = connect()
    rows = conn.execute("SELECT * FROM params").fetchall()
    conn.close()
    return {r["key"]: _decode(r["value"], r["value_type"]) for r in rows}


def get_params_detail() -> list[dict]:
    conn = connect()
    rows = conn.execute("SELECT * FROM params ORDER BY rowid").fetchall()
    conn.close()
    out = []
    for r in rows:
        out.append({
            "key": r["key"], "name": r["name"], "value": _decode(r["value"], r["value_type"]),
            "type": r["value_type"], "editable": bool(r["editable"]), "unit": r["unit"],
            "group": r["grp"], "note": r["note"],
            "options": json.loads(r["options"] or "[]"), "updated_at": r["updated_at"],
        })
    return out


# 轮转方向配置：order=部门链顺序，shifts=各科室班次（岗位）顺序
ROTATION_DEFAULT = {"order": [], "shifts": {}}


def _normalize_rotation_chain(value) -> str:
    """校验并规范化 rotation_chain，禁止写入脏值；非法时抛 ValueError。"""
    if isinstance(value, (dict, list)):
        obj = value
    else:
        try:
            obj = json.loads(str(value or "").strip() or "{}")
        except Exception:
            raise ValueError("轮转方向配置须为合法 JSON")
    if not isinstance(obj, dict):
        raise ValueError("轮转方向配置须为 JSON 对象")
    order = obj.get("order") or []
    shifts = obj.get("shifts") or {}
    if not isinstance(order, list):
        raise ValueError("轮转方向配置中 order 须为部门数组")
    if not isinstance(shifts, dict):
        raise ValueError("轮转方向配置中 shifts 须为对象")
    clean_order = []
    for code in order:
        code = str(code).strip()
        if code and code not in clean_order:
            clean_order.append(code)
    clean_shifts = {}
    for mod, seq in shifts.items():
        mod = str(mod).strip()
        if not mod:
            continue
        if not isinstance(seq, list):
            raise ValueError(f"科室 {mod} 的班次顺序须为数组")
        codes = []
        for pc in seq:
            pc = str(pc).strip()
            if pc and pc not in codes:
                codes.append(pc)
        clean_shifts[mod] = codes
    return json.dumps({"order": clean_order, "shifts": clean_shifts},
                      ensure_ascii=False, separators=(",", ":"))


def set_param(key: str, value, operator: str = "admin", reason: str = "") -> dict:
    conn = connect()
    row = conn.execute("SELECT * FROM params WHERE key=?", (key,)).fetchone()
    if not row:
        conn.close()
        raise KeyError(key)
    if not row["editable"]:
        conn.close()
        raise ValueError("该参数为硬性规则，不可修改")
    t = row["value_type"]
    # 合法性校验
    if t == "int":
        value = int(value)
        if key in ("min_rest_days_per_year",) and not (0 <= value <= 366):
            conn.close()
            raise ValueError("休息天数须为 0—366 之间的整数")
        if key == "legal_holiday_days" and not (0 <= value <= 31):
            conn.close()
            raise ValueError("法定节假日天数须在 0—31 之间")
        if key in ("max_consecutive_work_days",) and not (1 <= value <= 14):
            conn.close()
            raise ValueError("连续上班上限须在 1—14 之间")
        if value < 0:
            conn.close()
            raise ValueError("参数不能为负数")
    elif t == "float":
        value = float(value)
    elif t == "bool":
        value = bool(value)
    elif t == "enum":
        value = str(value)
        try:
            _opts = json.loads(row["options"] or "[]")
        except Exception:
            _opts = []
        if not isinstance(_opts, list) or not _opts:
            conn.close()
            raise ValueError("该参数未配置合法枚举值，无法保存")
        _allowed = [str(o) for o in _opts]
        if value not in _allowed:
            conn.close()
            raise ValueError("取值不合法，允许的值：" + " / ".join(_allowed))
    else:
        value = str(value)
        if key == "rotation_chain":
            try:
                value = _normalize_rotation_chain(value)
            except ValueError:
                conn.close()
                raise
    old = row["value"]
    conn.execute("UPDATE params SET value=?, updated_at=? WHERE key=?",
                 (json.dumps(value, ensure_ascii=False), now(), key))
    conn.execute("INSERT INTO param_versions(key,name,old_value,new_value,operator,reason,created_at)"
                 " VALUES(?,?,?,?,?,?,?)",
                 (key, row["name"], old, json.dumps(value, ensure_ascii=False), operator, reason, now()))
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("参数修改", key, f"{row['name']}：{old} → {json.dumps(value, ensure_ascii=False)}",
                  operator, now()))
    conn.commit()
    conn.close()
    return {"key": key, "old": json.loads(old), "new": value}


def get_param_versions(limit: int = 100) -> list[dict]:
    conn = connect()
    rows = conn.execute("SELECT * FROM param_versions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ 模块
def get_modules() -> list[dict]:
    conn = connect()
    rows = conn.execute("SELECT * FROM modules").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def set_module_enabled(code: str, enabled: bool, operator: str = "admin") -> dict:
    conn = connect()
    row = conn.execute("SELECT * FROM modules WHERE code=?", (code,)).fetchone()
    if not row:
        conn.close()
        raise KeyError(code)
    conn.execute("UPDATE modules SET enabled=?, updated_at=? WHERE code=?",
                 (1 if enabled else 0, now(), code))
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("药房岗位信息启停", code,
                  f"{row['name']}：{'启用' if row['enabled'] else '停用'} → {'启用' if enabled else '停用'}",
                  operator, now()))
    conn.commit()
    conn.close()
    return {"code": code, "enabled": enabled}


# ------------------------------------------------------------------ 人员
def get_staff(active_only: bool = False) -> list[dict]:
    conn = connect()
    sql = "SELECT * FROM staff" + (" WHERE active=1" if active_only else "") + " ORDER BY id"
    rows = conn.execute(sql).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["modules"] = json.loads(d["modules"] or "[]")
        d["posts"] = json.loads(d["posts"] or "[]")
        out.append(d)
    return out


def get_leaves(staff_code: str = "", start: str = "", end: str = "",
               status: str = "active", year=None) -> list[dict]:
    """读取请假登记记录；按人/区间/状态过滤，区间过滤为「有交集即命中」。"""
    conn = connect()
    sql = "SELECT * FROM staff_leaves WHERE 1=1"
    args: list = []
    if status:
        sql += " AND IFNULL(status,'active')=?"
        args.append(status)
    if staff_code:
        sql += " AND staff_code=?"
        args.append(str(staff_code))
    sql += " ORDER BY start_date, staff_code, id"
    rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    conn.close()
    out = []
    for r in rows:
        if start and (r.get("end_date") or "") < start:
            continue
        if end and (r.get("start_date") or "") > end:
            continue
        if year and not ((r.get("start_date") or "")[:4] == str(year)
                         or (r.get("end_date") or "")[:4] == str(year)):
            continue
        out.append(r)
    return out


def _leave_dup(conn, rec: dict):
    return conn.execute(
        "SELECT id FROM staff_leaves WHERE staff_code=? AND leave_type=? AND start_date=? "
        "AND end_date=? AND IFNULL(status,'active')='active'",
        (rec["staff_code"], rec["leave_type"], rec["start_date"], rec["end_date"])).fetchone()


def _fill_staff_name(conn, rec: dict) -> dict:
    """请假记录缺姓名时按工号补全（前端可能只传工号）。"""
    if rec.get("staff_name"):
        return rec
    row = conn.execute("SELECT name FROM staff WHERE code=?", (rec["staff_code"],)).fetchone()
    if row and row["name"]:
        rec["staff_name"] = row["name"]
    return rec


def add_leave(payload: dict, operator: str = "admin") -> dict:
    """新增请假登记（同一人/同类型/同区间重复登记会被拒绝）。"""
    from . import leaves as leave_util
    rec = leave_util.normalize_record(payload)
    conn = connect()
    rec = _fill_staff_name(conn, rec)
    dup = _leave_dup(conn, rec)
    if dup:
        conn.close()
        raise ValueError("同一人员、同类型、同区间的请假已登记（#{0}）".format(dup["id"]))
    cur = conn.execute(
        "INSERT INTO staff_leaves(staff_code,staff_name,leave_type,start_date,end_date,days,"
        "status,note,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (rec["staff_code"], rec["staff_name"], rec["leave_type"], rec["start_date"],
         rec["end_date"], rec["days"], "active", rec["note"], operator, now(), now()))
    leave_id = cur.lastrowid
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("请假登记", "leave#{0}".format(leave_id),
                  "{0} {1} {2}~{3} 共 {4} 天".format(rec["staff_name"] or rec["staff_code"],
                                                    rec["leave_type_name"], rec["start_date"],
                                                    rec["end_date"], rec["days"]), operator, now()))
    conn.commit()
    conn.close()
    return dict(rec, id=leave_id)


def update_leave(leave_id: int, payload: dict, operator: str = "admin") -> dict:
    """修改请假登记（区间 / 类型 / 备注）。"""
    from . import leaves as leave_util
    conn = connect()
    row = conn.execute("SELECT * FROM staff_leaves WHERE id=?", (int(leave_id),)).fetchone()
    if not row:
        conn.close()
        raise KeyError(leave_id)
    merged = dict(row)
    merged.update({k: v for k, v in (payload or {}).items() if v not in (None, "")})
    rec = leave_util.normalize_record(merged)
    rec = _fill_staff_name(conn, rec)
    conn.execute(
        "UPDATE staff_leaves SET staff_code=?, staff_name=?, leave_type=?, start_date=?, "
        "end_date=?, days=?, note=?, updated_at=? WHERE id=?",
        (rec["staff_code"], rec["staff_name"], rec["leave_type"], rec["start_date"],
         rec["end_date"], rec["days"], rec["note"], now(), int(leave_id)))
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("请假修改", "leave#{0}".format(leave_id),
                  "{0} {1} {2}~{3} 共 {4} 天".format(rec["staff_name"] or rec["staff_code"],
                                                    rec["leave_type_name"], rec["start_date"],
                                                    rec["end_date"], rec["days"]), operator, now()))
    conn.commit()
    conn.close()
    return dict(rec, id=int(leave_id))


def set_leave_status(leave_id: int, status: str, operator: str = "admin") -> dict:
    """作废 / 恢复请假登记（不做物理删除，保留审计痕迹）。"""
    new_status = "void" if str(status) == "void" else "active"
    conn = connect()
    row = conn.execute("SELECT * FROM staff_leaves WHERE id=?", (int(leave_id),)).fetchone()
    if not row:
        conn.close()
        raise KeyError(leave_id)
    conn.execute("UPDATE staff_leaves SET status=?, updated_at=? WHERE id=?",
                 (new_status, now(), int(leave_id)))
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("请假作废" if new_status == "void" else "请假恢复", "leave#{0}".format(leave_id),
                  "{0} {1}~{2}".format(row["staff_name"] or row["staff_code"],
                                       row["start_date"], row["end_date"]), operator, now()))
    conn.commit()
    conn.close()
    return {"id": int(leave_id), "status": new_status}


def import_leaves(records: list, operator: str = "admin", mode: str = "append") -> dict:
    """批量导入请假登记；mode=replace 时先作废原有有效记录再写入。"""
    from . import leaves as leave_util
    recs = leave_util.normalize_records(records)
    conn = connect()
    if mode == "replace":
        conn.execute("UPDATE staff_leaves SET status='void', updated_at=? "
                     "WHERE IFNULL(status,'active')='active'", (now(),))
    added, skipped, errors = 0, 0, []
    for rec in recs:
        if _leave_dup(conn, rec):
            skipped += 1
            continue
        rec = _fill_staff_name(conn, rec)
        if not rec["staff_name"]:
            errors.append("工号 {0} 在人员档案中不存在，已跳过（{1}~{2}）".format(
                rec["staff_code"], rec["start_date"], rec["end_date"]))
            skipped += 1
            continue
        conn.execute(
            "INSERT INTO staff_leaves(staff_code,staff_name,leave_type,start_date,end_date,days,"
            "status,note,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (rec["staff_code"], rec["staff_name"], rec["leave_type"], rec["start_date"],
             rec["end_date"], rec["days"], "active", rec["note"], operator, now(), now()))
        added += 1
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("请假导入", "staff_leaves",
                  "新增 {0} 条 / 跳过重复 {1} 条（{2}）".format(added, skipped, mode), operator, now()))
    conn.commit()
    conn.close()
    return {"added": added, "skipped": skipped, "errors": errors, "mode": mode}


def update_staff(staff_id: int, payload: dict, operator: str = "admin") -> dict:
    conn = connect()
    row = conn.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone()
    if not row:
        conn.close()
        raise KeyError(staff_id)
    if "code" in payload:
        new_code = str(payload.get("code") or "").strip()
        if not new_code:
            conn.close()
            raise ValueError("工号不能为空")
        dup = conn.execute("SELECT id FROM staff WHERE code=? AND id=?",
                           (new_code, staff_id)).fetchone()
        if not dup:
            other = conn.execute("SELECT id,name FROM staff WHERE code=? AND id<>?",
                                 (new_code, staff_id)).fetchone()
            if other:
                conn.close()
                raise ValueError(f"工号 {new_code} 已被其他人员占用（{other['name']}）")
        payload = dict(payload)
        payload["code"] = new_code
    fields, values, changes = [], [], []
    payload = dict(payload)
    if "work_weekdays" in payload:
        _wd = norm_work_weekdays(payload.get("work_weekdays"))
        if _wd == "0000000":
            conn.close()
            raise ValueError("可上班星期每周至少选择 1 天")
        payload["work_weekdays"] = _wd
    if "holiday_off" in payload:
        payload["holiday_off"] = 1 if payload.get("holiday_off") in (1, "1", True, "true", "True") else 0
    for k in ("code", "name", "title", "is_third_party", "annual_leave_days", "hire_date",
              "leave_date", "active", "work_weekdays", "holiday_off"):
        if k in payload:
            fields.append(f"{k}=?")
            values.append(payload[k])
            changes.append(f"{k}:{row[k]}→{payload[k]}")
    for k in ("modules", "posts"):
        if k in payload:
            fields.append(f"{k}=?")
            values.append(json.dumps(payload[k], ensure_ascii=False))
            changes.append(f"{k}:{row[k]}→{json.dumps(payload[k], ensure_ascii=False)}")
    if not fields:
        conn.close()
        return {"updated": False}
    fields.append("updated_at=?")
    values.append(now())
    values.append(staff_id)
    conn.execute(f"UPDATE staff SET {', '.join(fields)} WHERE id=?", values)
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("人员配置修改", row["code"], "；".join(changes), operator, now()))
    conn.commit()
    conn.close()
    return {"updated": True}


def add_staff(payload: dict, operator: str = "admin") -> dict:
    """新增人员信息（工号留空则自动生成）。"""
    conn = connect()
    name = str(payload.get("name") or "").strip()
    if not name:
        conn.close()
        raise ValueError("姓名不能为空")
    code = str(payload.get("code") or "").strip()
    if code:
        if conn.execute("SELECT id FROM staff WHERE code=?", (code,)).fetchone():
            conn.close()
            raise ValueError(f"工号 {code} 已存在，请更换")
    else:
        seq = 0
        while True:
            seq += 1
            code = f"药师{seq}"
            if not conn.execute("SELECT id FROM staff WHERE code=?", (code,)).fetchone():
                break
    try:
        leave = int(payload.get("annual_leave_days"))
    except (TypeError, ValueError):
        leave = 5
    leave = max(0, min(30, leave))
    modules = payload.get("modules") or []
    posts = payload.get("posts") or []
    wd = norm_work_weekdays(payload.get("work_weekdays"))
    holiday_off = 1 if payload.get("holiday_off") in (1, "1", True, "true", "True") else 0
    conn.execute(
        "INSERT INTO staff(code,name,title,is_third_party,annual_leave_days,hire_date,"
        "leave_date,modules,posts,active,work_weekdays,holiday_off,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (code, name, str(payload.get("title") or "").strip(),
         1 if payload.get("is_third_party") else 0, leave,
         payload.get("hire_date") or None, payload.get("leave_date") or None,
         json.dumps(modules, ensure_ascii=False), json.dumps(posts, ensure_ascii=False),
         1 if payload.get("active", 1) else 0, wd, holiday_off, now()))
    new_id = conn.execute("SELECT last_insert_rowid() i").fetchone()["i"]
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("人员信息新增", code,
                  f"{name}｜资质={payload.get('title') or '-'}｜年假={leave}天｜"
                  f"归属模块={','.join(modules) or '-'}", operator, now()))
    conn.commit()
    conn.close()
    return {"id": new_id, "code": code, "msg": f"已新增员工 {name}（{code}）"}


def delete_staff(staff_id: int, operator: str = "admin") -> dict:
    """删除人员信息（物理删除该条记录）。"""
    conn = connect()
    row = conn.execute("SELECT * FROM staff WHERE id=?", (staff_id,)).fetchone()
    if not row:
        conn.close()
        raise KeyError(staff_id)
    posts = json.loads(row["posts"] or "[]")
    modules = json.loads(row["modules"] or "[]")
    conn.execute("DELETE FROM staff WHERE id=?", (staff_id,))
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("人员信息删除", row["code"],
                  f"{row['name']}｜归属模块={','.join(modules) or '-'}｜"
                  f"年假={row['annual_leave_days']}天｜岗位 {len(posts)} 个", operator, now()))
    conn.commit()
    conn.close()
    return {"deleted": True, "name": row["name"], "code": row["code"],
            "msg": f"已删除员工 {row['name']}（{row['code']}）"}


# ------------------------------------------------------------------ 日历
def _calendar_rows(conn, year: int):
    try:
        return conn.execute(
            "SELECT day,name,kind,holiday_key,holiday_seq FROM holidays WHERE year=? ORDER BY day",
            (year,)).fetchall()
    except sqlite3.OperationalError:
        return conn.execute("SELECT day,name,kind FROM holidays WHERE year=? ORDER BY day",
                            (year,)).fetchall()


def get_calendar(year: int) -> dict[str, dict]:
    """读取某年逐日日历（含节日归组与“第几天”）。"""
    conn = connect()
    try:
        rows = _calendar_rows(conn, int(year))
    finally:
        conn.close()
    holidays, adjusted, meta = {}, set(), {}
    for r in rows:
        d = dict(r)
        if str(d.get("kind") or "") == "adjusted":
            adjusted.add(d["day"])
            continue
        holidays[d["day"]] = d.get("name") or ""
        key = str(d.get("holiday_key") or "").strip()
        if key:
            meta[d["day"]] = {"key": key, "seq": int(d.get("holiday_seq") or 0)}
    return build_year_calendar(int(year), holidays, adjusted, meta)


def get_calendar_entries(year: int) -> list[dict]:
    """原始日历条目（供前端表格编辑与导出）。"""
    conn = connect()
    try:
        rows = _calendar_rows(conn, int(year))
    finally:
        conn.close()
    out = []
    for r in rows:
        d = dict(r)
        out.append({
            "day": d["day"], "name": d.get("name") or "",
            "kind": str(d.get("kind") or "holiday"),
            "holiday_key": str(d.get("holiday_key") or ""),
            "holiday_seq": int(d.get("holiday_seq") or 0),
        })
    return out


def calendar_years() -> list[int]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT DISTINCT year FROM holidays WHERE year IS NOT NULL ORDER BY year").fetchall()
    finally:
        conn.close()
    return [int(r["year"]) for r in rows]


def replace_calendar(year: int, entries: list[dict], operator: str = "admin",
                     reason: str = "日历导入") -> dict:
    """整年替换日历：先清空该年记录再写入，并回填节日归组与“第几天”。"""
    year = int(year)
    holidays: dict[str, str] = {}
    adjusted: set[str] = set()
    extra: dict[str, dict] = {}
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        day = norm_day(e.get("day"))
        if not day or int(day[:4]) != year:
            continue
        kind = str(e.get("kind") or "holiday").strip().lower()
        if kind == "adjusted":
            adjusted.add(day)
            continue
        holidays[day] = str(e.get("name") or "").strip() or "节假日"
        key = str(e.get("holiday_key") or "").strip()
        try:
            seq = int(e.get("holiday_seq") or e.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        if key or seq:
            extra[day] = {"key": key, "seq": seq}
    groups = build_holiday_groups(year, holidays, extra)
    rows = []
    for day, name in holidays.items():
        gkey, gseq, _ = groups.get(day, ("", 0, 0))
        rows.append((year, day, name, "holiday", gkey, gseq))
    for day in adjusted:
        rows.append((year, day, "调休上班", "adjusted", "", 0))
    conn = connect()
    try:
        conn.execute("DELETE FROM holidays WHERE year=?", (year,))
        conn.executemany(
            "INSERT OR REPLACE INTO holidays(year,day,name,kind,holiday_key,holiday_seq)"
            " VALUES(?,?,?,?,?,?)", rows)
        conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at)"
                     " VALUES(?,?,?,?,?)",
                     ("日历整年替换", str(year),
                      f"{reason}：法定节假日 {len(holidays)} 天、调休上班 {len(adjusted)} 天",
                      operator, now()))
        conn.commit()
    finally:
        conn.close()
    return {"year": year, "holidays": len(holidays), "adjusted": len(adjusted),
            "groups": len({v[0] for v in groups.values()})}


def set_calendar(entries: list[dict]) -> int:
    conn = connect()
    n = 0
    for e in entries:
        day = e["day"]
        conn.execute("INSERT OR REPLACE INTO holidays(year,day,name,kind) VALUES(?,?,?,?)",
                     (int(day[:4]), day, e.get("name", ""), e.get("kind", "holiday")))
        n += 1
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("节假日日历导入", "calendar", f"导入 {n} 条", "admin", now()))
    conn.commit()
    conn.close()
    return n


# ------------------------------------------------------- 节假日岗位规则（按天×按岗位）
def get_holiday_rules(year: int | None = None) -> list[dict]:
    conn = connect()
    try:
        if year:
            rows = conn.execute(
                "SELECT * FROM holiday_post_rules WHERE year=? ORDER BY holiday_key, module, post_code",
                (int(year),)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM holiday_post_rules ORDER BY year DESC, holiday_key, module, post_code").fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["open"] = 1 if (d.get("open") or 0) else 0
        d["staff_count"] = int(d.get("staff_count") or 1)
        d["day_scope_text"] = day_scope_text(d.get("day_scope"))
        out.append(d)
    return out


def holiday_rule_map(year: int) -> dict[str, list]:
    """{节日键: [规则...]}，供排班引擎按日命中。"""
    return holiday_rule_index(get_holiday_rules(year))


def save_holiday_rule(payload: dict, operator: str = "admin") -> dict:
    """新增或修改一条节假日岗位规则。"""
    from .model import MODULES
    try:
        year = int(payload.get("year"))
    except (TypeError, ValueError):
        raise ValueError("规则年份不正确")
    if not (2000 <= year <= 2100):
        raise ValueError("规则年份超出范围")
    module = str(payload.get("module") or "").strip().upper()
    if module not in MODULES:
        raise ValueError(f"未知药房模块：{module or '-'}")
    code = str(payload.get("post_code") or "").strip().upper()
    if not code:
        raise ValueError("请选择岗位")
    post = next((p for p in get_module_posts(module) if p["code"] == code), None)
    if not post:
        raise ValueError(f"{module} 下不存在岗位 {code}")
    scope = str(payload.get("day_scope") or "").strip()
    kind = str(payload.get("scope_kind") or "").strip() or None
    if kind:
        scope = format_day_scope(kind, payload.get("scope_start"), payload.get("scope_end"))
    if not parse_day_scope(scope):
        raise ValueError("规则粒度不正确，应为 seq:4-7 或 date:2027-10-04")
    try:
        cnt = int(payload.get("staff_count") or 1)
    except (TypeError, ValueError):
        raise ValueError("岗位人数必须为整数")
    if not (1 <= cnt <= 50):
        raise ValueError("岗位人数须在 1—50 之间")
    hkey = str(payload.get("holiday_key") or "").strip()
    open_flag = 0 if str(payload.get("open")) in ("0", "false", "False", "off") else 1
    note = str(payload.get("note") or "").strip()
    rule_id = payload.get("id")
    conn = connect()
    try:
        if rule_id:
            row = conn.execute("SELECT id FROM holiday_post_rules WHERE id=?", (int(rule_id),)).fetchone()
            if not row:
                raise KeyError(rule_id)
            conn.execute(
                "UPDATE holiday_post_rules SET year=?, holiday_key=?, module=?, post_code=?, post_name=?,"
                " day_scope=?, staff_count=?, open=?, note=?, updated_at=? WHERE id=?",
                (year, hkey, module, code, post["name"], scope, cnt, open_flag, note, now(), int(rule_id)))
            new_id = int(rule_id)
            action = "节假日岗位规则修改"
        else:
            cur = conn.execute(
                "INSERT INTO holiday_post_rules(year,holiday_key,module,post_code,post_name,day_scope,"
                "staff_count,open,note,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (year, hkey, module, code, post["name"], scope, cnt, open_flag, note, now()))
            new_id = cur.lastrowid
            action = "节假日岗位规则新增"
        conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                     (action, f"rule#{new_id}",
                      f"{year} {hkey or '全部节日'} {module} {post['name']} {day_scope_text(scope)} "
                      f"{'开放' if open_flag else '不开放'} {cnt} 人",
                      operator, now()))
        conn.commit()
    finally:
        conn.close()
    return {"id": new_id, "msg": "规则已保存"}


def delete_holiday_rule(rule_id: int, operator: str = "admin") -> dict:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM holiday_post_rules WHERE id=?", (int(rule_id),)).fetchone()
        if not row:
            raise KeyError(rule_id)
        conn.execute("DELETE FROM holiday_post_rules WHERE id=?", (int(rule_id),))
        conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                     ("节假日岗位规则删除", f"rule#{rule_id}",
                      f"{row['year']} {row['module']} {row['post_name']} {day_scope_text(row['day_scope'])}",
                      operator, now()))
        conn.commit()
    finally:
        conn.close()
    return {"deleted": True}


def replace_holiday_rules(year: int, rows: list[dict], operator: str = "admin") -> dict:
    """整年覆盖规则（供导入使用）。"""
    year = int(year)
    conn = connect()
    try:
        conn.execute("DELETE FROM holiday_post_rules WHERE year=?", (year,))
        conn.commit()
    finally:
        conn.close()
    for r in rows or []:
        save_holiday_rule({**r, "year": year}, operator=operator)
    return {"year": year, "saved": len(rows or [])}


# ------------------------------------------------------------------ 正式排班
_SNAP_DAILY_KEYS = ("day", "weekday", "type", "demand", "covered", "gap", "on_duty", "detail")
_SNAP_META_KEYS = ("start", "end", "days", "year", "dept_codes", "staff_count", "params",
                   "holiday_rules", "generated_at", "headcount", "param_overrides",
                   "leaves", "leave_summary", "sim_id")


def _snapshot_payload(result) -> str:
    """把完整试算结果压成正式排班快照，供版本明细 / KPI / 导出 Excel 复用同一口径。

    老版本该字段为空，读取逻辑自动回落到「按当前人员档案补算」，既有版本可读性不变。
    """
    meta = result.get("meta") or {}
    payload = {
        "meta": {k: meta.get(k) for k in _SNAP_META_KEYS if k in meta},
        "summary": result.get("summary") or {},
        "staff_stats": result.get("staff_stats") or [],
        "daily": [{k: d.get(k) for k in _SNAP_DAILY_KEYS} for d in (result.get("daily") or [])],
        "assignments": [{"day": a.get("day"), "module": a.get("module"),
                         "post_code": a.get("post_code"), "post_name": a.get("post_name"),
                         "shift_kind": a.get("shift_kind"), "staff_code": a.get("staff_code"),
                         "staff_name": a.get("staff_name")} for a in (result.get("assignments") or [])],
        "shortages": result.get("shortages") or [],
        "alerts": result.get("alerts") or [],
        "violations": result.get("violations") or [],
        "by_module": result.get("by_module") or {},
        "by_month": result.get("by_month") or {},
        "manual": result.get("manual") or {},
    }
    if result.get("rotation"):
        payload["rotation"] = result["rotation"]
    try:
        return json.dumps(payload, ensure_ascii=False)
    except Exception:
        return ""


def get_run_snapshot(run_id) -> dict:
    """读取正式排班完整快照；老版本无快照时返回 {}。"""
    conn = connect()
    row = conn.execute("SELECT snapshot FROM schedule_runs WHERE id=?", (run_id,)).fetchone()
    conn.close()
    if not row or not row["snapshot"]:
        return {}
    try:
        return json.loads(row["snapshot"]) or {}
    except Exception:
        return {}


def publish_run(result: dict, title: str, operator: str = "admin") -> int:
    conn = connect()
    cur = conn.execute(
        "INSERT INTO schedule_runs(title,start,end,dept_codes,staff_count,summary,status,operator,"
        "created_at,published_at,snapshot) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (title, result["meta"]["start"], result["meta"]["end"],
         json.dumps(result["meta"]["dept_codes"], ensure_ascii=False),
         result["meta"]["staff_count"],
         # summary 内附带模拟结果的人员统计快照：正式排班后续查看/导出直接复用同一份
         # 年假天数 / 本月休天数 / 结余天数 口径，不再另行重算
         json.dumps(dict(result["summary"], staff_stats=result.get("staff_stats") or [],
                         leaves=(result.get("meta") or {}).get("leaves") or []),
                    ensure_ascii=False),
         "published", operator, now(), now(), _snapshot_payload(result)))
    run_id = cur.lastrowid
    rows = [(run_id, a["day"], a["module"], a["post_code"], a["post_name"], a["shift_kind"],
             a["staff_code"], a["staff_name"]) for a in result["assignments"]]
    conn.executemany("INSERT INTO assignments(run_id,day,module,post_code,post_name,shift_kind,"
                     "staff_code,staff_name) VALUES(?,?,?,?,?,?,?,?)", rows)
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("排班发布", f"run#{run_id}", f"{title} 共 {len(rows)} 条班次", operator, now()))
    conn.commit()
    conn.close()
    return run_id


def void_run(run_id: int, operator: str = "admin", reason: str = "") -> dict:
    """作废正式排班版本：仅改状态，保留历史班次数据与留痕，可追溯"""
    conn = connect()
    row = conn.execute("SELECT * FROM schedule_runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        conn.close()
        raise KeyError(run_id)
    if row["status"] == "void":
        conn.close()
        return {"run_id": run_id, "status": "void", "changed": False}
    conn.execute("UPDATE schedule_runs SET status='void' WHERE id=?", (run_id,))
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 ("版本作废", f"run#{run_id}",
                  f"{row['title']}（{row['status']} → void）{('；原因：' + reason) if reason else ''}",
                  operator, now()))
    conn.commit()
    conn.close()
    return {"run_id": run_id, "status": "void", "changed": True}


def list_runs() -> list[dict]:
    conn = connect()
    rows = conn.execute("SELECT * FROM schedule_runs ORDER BY id DESC LIMIT 50").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_run(run_id: int) -> dict:
    """读取单个排班版本（含 summary 解析）。
    正式排班「版本明细」矩阵的人员统计直接取 summary 内的 staff_stats 快照，
    与模拟排班、导出同一份口径，不在前端另算。"""
    conn = connect()
    row = conn.execute("SELECT * FROM schedule_runs WHERE id=?", (run_id,)).fetchone()
    conn.close()
    if not row:
        raise KeyError(run_id)
    d = dict(row)
    for key in ("summary", "dept_codes"):
        try:
            d[key] = json.loads(d.get(key) or ("{}" if key == "summary" else "[]"))
        except Exception:
            d[key] = {} if key == "summary" else []
    return d


def get_assignments(run_id: int) -> list[dict]:
    conn = connect()
    rows = conn.execute("SELECT * FROM assignments WHERE run_id=? ORDER BY day, module, post_code",
                        (run_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ------------------------------------------------- 剩余年假（跟随正式排班）口径
def published_runs() -> list[dict]:
    """全部「已发布」正式排班版本，按发布先后升序；作废（void）版本不参与。

    人员信息页的剩余年假以这些版本累计，与「正式排班 → 版本明细」同源，
    避免「明细页剩 10 天、人员信息页剩 3 天」的口径打架。
    """
    conn = connect()
    rows = conn.execute(
        "SELECT id,title,start,end,status,summary,created_at FROM schedule_runs "
        "WHERE IFNULL(status,'published')='published' ORDER BY id ASC").fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["summary"] = json.loads(d.get("summary") or "{}")
        except Exception:
            d["summary"] = {}
        out.append(d)
    return out


def latest_published_run() -> dict | None:
    """最近一次「已发布」的正式排班版本（作废版本排除），供页面标注基准版本。"""
    runs = published_runs()
    return runs[-1] if runs else None


def annual_leave_usage(staff: list[dict] | None = None) -> dict:
    """剩余年假取数口径（全系统唯一处，前端与导出都从这里取，禁止另立标准）。

    口径：
    1. 基准 = 全部「已发布」正式排班版本（published_runs，作废版本排除）的年假消耗累计；
       同一个人同一天若被多个版本覆盖，只计一次并以较新版本为准，避免重复扣减。
    2. 消耗按日期展开取数，统一经 app.leaves.build_index 处理请假登记，只统计
       leave_type=annual（年假）；病假、事假不扣年假。类型字典唯一定义在
       app/leaves.LEAVE_TYPES，严禁在此另写一套字符串判定。
    3. 取数顺序：版本发布快照 meta.leaves → 版本 summary.leaves；
       两者都缺（改造前老版本）时才回退到该版本区间内的当前有效请假登记。
       若某版本连请假明细都没有、只有 staff_stats，则按该版本 staff_stats 的
       annual_leave_used 补记（无日期，只在本人无其它带日期消耗时生效）。
    4. 剩余年假 = max(0, 当前人员档案「年假天数」 − 已用年假)；总额字段被改大改小时
       剩余数同步重算，超出总额时另给 over 天数。人员档案的「年假天数」本身永不被改写。

    返回 {"basis": {...}, "by_code": {staff_code: {total, used, raw_used, remaining, over}}}。
    """
    from . import leaves as leave_util      # 唯一请假口径，避免重复实现

    if staff is None:
        staff = get_staff()
    totals = {str(s.get("code")): max(0, int(s.get("annual_leave_days") or 0)) for s in staff}

    day_map: dict[str, dict] = {}           # code -> {date: leave_type}
    undated: dict[str, int] = {}            # code -> 仅有统计无明细时补记的年假天数
    runs = published_runs()
    dated_versions = 0
    for run in runs:
        rid = int(run["id"])
        try:
            snap = get_run_snapshot(rid) or {}
        except Exception:
            snap = {}
        summary = run.get("summary") or {}
        records = (snap.get("meta") or {}).get("leaves") or summary.get("leaves") or []
        stats = snap.get("staff_stats") or summary.get("staff_stats") or []
        if records:
            dated_versions += 1
            try:
                idx = leave_util.build_index(records, run.get("start"), run.get("end"))
            except Exception:
                idx = {}
            for code, days in (idx.get("by_code") or {}).items():
                tgt = day_map.setdefault(str(code), {})
                for day, ltype in (days or {}).items():
                    tgt[day] = ltype        # 同一天多版本覆盖时，后发布版本生效
        elif stats:
            for st in stats:
                code = str(st.get("code") or "").strip()
                if not code:
                    continue
                val = st.get("annual_leave_used")
                if val is None:
                    val = st.get("leave_annual")
                try:
                    val = int(val or 0)
                except (TypeError, ValueError):
                    val = 0
                if val > 0:
                    undated[code] = max(undated.get(code, 0), val)

    used: dict[str, int] = {}
    for code, days in day_map.items():
        used[code] = sum(1 for t in days.values() if leave_util.norm_type(t) == "annual")
    for code, n in undated.items():
        if code not in day_map:
            used[code] = max(used.get(code, 0), n)

    basis = {"run_id": None, "title": "", "start": "", "end": "",
             "published_at": "", "version_ids": [], "version_count": 0,
             "source": "none",
             "source_text": "暂无已发布正式排班，剩余年假＝年假天数"}
    if runs:
        last = runs[-1]
        ids = [int(r["id"]) for r in runs]
        basis.update({
            "run_id": ids[-1], "title": last.get("title") or "",
            "start": last.get("start") or "", "end": last.get("end") or "",
            "published_at": last.get("created_at") or "",
            "version_ids": ids, "version_count": len(ids),
        })
        if dated_versions:
            basis["source"] = "published_runs" if len(ids) > 1 else "snapshot"
            basis["source_text"] = (
                "累计 %d 个已发布正式排班版本（%s）的年假扣减，同一天只计一次"
                % (len(ids), "、".join("#%d" % x for x in ids)) if len(ids) > 1 else
                "跟随正式排班版本 #%d（%s~%s）的年假扣减"
                % (ids[-1], last.get("start") or "", last.get("end") or ""))
        else:
            basis["source"] = "stats"
            basis["source_text"] = "按已发布正式排班的年假统计折算（无逐日请假明细）"

    by_code: dict[str, dict] = {}
    for code, total in totals.items():
        raw = max(0, int(used.get(code) or 0))
        eff = min(total, raw)
        by_code[code] = {"total": total, "used": eff, "raw_used": raw,
                         "remaining": max(0, total - eff), "over": max(0, raw - total)}
    basis["used_total"] = sum(v["used"] for v in by_code.values())
    basis["remaining_total"] = sum(v["remaining"] for v in by_code.values())
    return {"basis": basis, "by_code": by_code}

# ------------------------------------------------------------------ 日志
def get_audit(limit: int = 200) -> list[dict]:
    conn = connect()
    rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def log(action: str, target: str, detail: str, operator: str = "admin") -> None:
    conn = connect()
    conn.execute("INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                 (action, target, detail, operator, now()))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------- 药房岗位配置（可维护）
_POST_SCHEMA = """
CREATE TABLE IF NOT EXISTS module_posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  module TEXT NOT NULL,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  time TEXT DEFAULT '',
  work_content TEXT DEFAULT '',
  shift_kind TEXT DEFAULT 'day',
  work_weekdays TEXT DEFAULT '',
  holiday_off INTEGER DEFAULT 0,
  allowed_titles TEXT DEFAULT '',
  priority INTEGER DEFAULT 1,
  sort_order INTEGER DEFAULT 0,
  active INTEGER DEFAULT 1,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS module_post_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  module TEXT, snapshot TEXT, operator TEXT, reason TEXT, created_at TEXT
);
"""

_POST_KINDS = ("day", "mid", "evening", "night")


def _post_weekdays(value, name: str = "") -> str:
    """岗位可排星期归一化；空串表示每天开岗，全 0 视为非法配置。"""
    wd = norm_work_weekdays(value)
    if wd == "0000000":
        raise ValueError(f"岗位「{name or '未命名'}」的可排星期每周至少选择 1 天")
    return wd

# 岗位默认工作内容（首次播种时写入，可在界面修改）
_DEFAULT_WORK_CONTENT = {
    "MZ-HD1": "门诊窗口发药前处方复核，核对品名、规格、数量、用法用量与配伍禁忌",
    "MZ-HD2": "门诊日中时段处方复核，处理退药与差错复核",
    "MZ-HD3": "门诊晚间延时服务窗口处方复核",
    "MZ-DP1": "按处方调配药品，规范贴签、装袋并向患者交代用法",
    "MZ-ZX": "用药咨询窗口接待，解答用法用量、不良反应与储存问题",
    "MZ-JD1": "候药区秩序维护、缺药登记与窗口临时补位",
    "MZ-JD2": "自助机与叫号设备值守，协助老年患者取药",
    "MZ-ZZ": "门诊现场人员调度、排班落实与当日处方质量抽查",
    "ZY-HD2": "住院医嘱集中复核，核对长期与临时医嘱摆药单",
    "ZY-DP2": "住院医嘱集中调配与核对装车",
    "ZY-HD4": "病区配送前二次核对，核对科室、床位与药品数量",
    "ZY-DP4": "全院药品配送与病区交接签收",
    "ZY-HD1": "早班住院医嘱复核与急送医嘱处理",
    "ZY-DP1": "早班住院药品调配与临时医嘱加急处理",
    "ZY-HD3": "中班住院医嘱复核与夜班交接前核对",
    "ZY-DP3": "下午医嘱调配与次日备药",
    "ZY-PJ": "片剂分包机操作、分包核对与耗材更换",
    "ZY-SM": "手术麻醉科药品备药、配送与麻醉处方核对",
    "ZY-ZZ": "住院药房现场调度、盘点与质量抽查",
    "JZ-JB": "急诊处方审核与发药，抢救用药绿色通道",
    "JZ-DY": "夜间急诊发药、抢救用药保障与急诊药品补充",
    "JZ-XY": "晚间急诊发药与夜班交接",
    "SZ-HD": "生殖中心处方复核，含特殊药品与冷链药品核对",
    "SZ-DP": "生殖中心药品调配与冷链药品交接",
    "KF-BK": "全院药品入库验收、上架与效期管理",
    "KF-K1": "药品出库复核与科室请领配发",
    "KF-K2": "库房盘点、温湿度记录与退货处理",
}


def init_module_posts() -> None:
    """建表并按内置岗位播种（仅在空表时执行）。"""
    from .model import POSTS
    conn = connect()
    try:
        conn.executescript(_POST_SCHEMA)
        _migrate_columns(conn)
        n = conn.execute("SELECT COUNT(*) AS c FROM module_posts").fetchone()["c"]
        if not n:
            ts = now()
            rows = []
            for m, lst in POSTS.items():
                for i, p in enumerate(lst):
                    rows.append((
                        m, p["code"], p["name"], p.get("time", ""),
                        _DEFAULT_WORK_CONTENT.get(p["code"], f"{p['name']}：按班次时间在岗完成本岗位日常作业"),
                        p.get("shift_kind", "day"), p.get("priority", i + 1), i, 1, ts,
                    ))
            conn.executemany(
                "INSERT OR IGNORE INTO module_posts(module,code,name,time,work_content,shift_kind,priority,sort_order,active,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        conn.commit()
    finally:
        conn.close()


def norm_allowed_titles(value) -> str:
    """规范化岗位任职资质：支持数组或逗号分隔字符串，输出英文逗号分隔、去重保序；空表示不限。"""
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        items = [str(x) for x in value]
    else:
        items = str(value).replace("，", ",").replace("、", ",").replace(";", ",").replace("；", ",").split(",")
    out: list[str] = []
    for x in items:
        t = str(x).strip()
        if t and t not in out:
            out.append(t)
    return ",".join(out)


def get_module_posts(module: str | None = None) -> list[dict]:
    """按模块返回岗位列表；module 为空返回全部。"""
    conn = connect()
    try:
        sql = ("SELECT module, code, name, time, work_content, shift_kind, work_weekdays,"
               " holiday_off, allowed_titles, priority, sort_order"
               " FROM module_posts WHERE active = 1")
        args: tuple = ()
        if module:
            sql += " AND module = ?"
            args = (module.upper(),)
        sql += " ORDER BY module, sort_order, priority, id"
        rows = conn.execute(sql, args).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["work_weekdays"] = norm_work_weekdays(d.get("work_weekdays"))
        d["holiday_off"] = 1 if (d.get("holiday_off") or 0) else 0
        d["allowed_titles"] = norm_allowed_titles(d.get("allowed_titles"))
        out.append(d)
    return out


def posts_map() -> dict[str, list[dict]]:
    """{模块: [岗位...]}，供排班引擎与前端使用。"""
    out: dict[str, list[dict]] = {}
    for p in get_module_posts():
        out.setdefault(p["module"], []).append(p)
    return out


def save_module_posts(module: str, rows: list[dict], operator: str = "admin",
                       reason: str = "岗位配置维护") -> list[dict]:
    """整表保存某药房岗位配置：支持新增、修改、删除，并同步人员可胜任岗位。"""
    from .model import MODULES
    module = (module or "").upper()
    if module not in MODULES:
        raise ValueError(f"未知药房模块：{module}")
    if not isinstance(rows, list):
        raise ValueError("posts 必须是岗位数组")
    if not rows:
        raise ValueError("每个药房至少保留 1 个岗位")
    if len(rows) > 60:
        raise ValueError("单个药房岗位数量上限 60 个")

    old = get_module_posts(module)
    old_codes = {p["code"] for p in old}
    prepared: list[dict] = []
    names: set[str] = set()
    codes: set[str] = set()
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            raise ValueError(f"第 {i + 1} 行数据格式不正确")
        name = str(r.get("name") or "").strip()
        if not name:
            raise ValueError(f"第 {i + 1} 行岗位名称不能为空")
        if len(name) > 30:
            raise ValueError(f"第 {i + 1} 行岗位名称过长（上限 30 字）")
        if name in names:
            raise ValueError(f"岗位名称重复：{name}")
        names.add(name)
        code = str(r.get("code") or "").strip().upper()
        if not code:
            n = i + 1
            code = f"{module}-P{n}"
            while code in codes or code in old_codes:
                n += 1
                code = f"{module}-P{n}"
        if not code.startswith(module + "-"):
            raise ValueError(f"岗位编码须以 {module}- 开头：{code}")
        if code in codes:
            raise ValueError(f"岗位编码重复：{code}")
        codes.add(code)
        kind = str(r.get("shift_kind") or "day")
        if kind not in _POST_KINDS:
            raise ValueError(f"班次类型不合法：{kind}")
        prepared.append({
            "module": module, "code": code, "name": name,
            "time": str(r.get("time") or "").strip(),
            "work_content": str(r.get("work_content") or "").strip(),
            "shift_kind": kind, "priority": i + 1, "sort_order": i, "active": 1,
            "work_weekdays": _post_weekdays(r.get("work_weekdays"), name),
            "holiday_off": 1 if r.get("holiday_off") in (1, "1", True, "true", "True", "on") else 0,
            "allowed_titles": norm_allowed_titles(r.get("allowed_titles")),
        })

    ts = now()
    snapshot = json.dumps(old, ensure_ascii=False)
    new_codes = [p["code"] for p in prepared]
    removed = old_codes - set(new_codes)
    conn = connect()
    try:
        conn.execute("DELETE FROM module_posts WHERE module = ?", (module,))
        conn.executemany(
            "INSERT INTO module_posts(module,code,name,time,work_content,shift_kind,work_weekdays,"
            "holiday_off,allowed_titles,priority,sort_order,active,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(p["module"], p["code"], p["name"], p["time"], p["work_content"],
              p["shift_kind"], p.get("work_weekdays", ""), p.get("holiday_off", 0),
              p.get("allowed_titles", ""),
              p["priority"], p["sort_order"], 1, ts)
             for p in prepared])
        conn.execute(
            "INSERT INTO module_post_versions(module, snapshot, operator, reason, created_at) VALUES (?,?,?,?,?)",
            (module, snapshot, operator, reason, ts))
        # 人员可胜任岗位同步：仅授予本次【真正新增】的岗位，删除岗位从人员名单移除。
        # 注意：绝不能把该模块全部岗位无条件追加给人员，否则胜任校验会形同虚设。
        added = set(new_codes) - old_codes
        synced: list[str] = []
        for s in conn.execute("SELECT id, code, modules, posts FROM staff").fetchall():
            try:
                mods = json.loads(s["modules"] or "[]")
                posts = json.loads(s["posts"] or "[]")
            except Exception:
                mods, posts = [], []
            changed = False
            if removed:
                kept = [c for c in posts if c not in removed]
                if len(kept) != len(posts):
                    posts, changed = kept, True
            if added and module in mods:
                for c in new_codes:
                    if c in added and c not in posts:
                        posts.append(c)
                        changed = True
            if changed:
                conn.execute("UPDATE staff SET posts = ?, updated_at = ? WHERE id = ?",
                             (json.dumps(posts, ensure_ascii=False), ts, s["id"]))
                synced.append(s["code"])
        if synced:
            conn.execute(
                "INSERT INTO audit_log(action,target,detail,operator,created_at) VALUES(?,?,?,?,?)",
                ("岗位同步人员", module,
                 f"同步 {len(synced)} 人：{','.join(synced[:10])}{'等' if len(synced) > 10 else ''}"
                 f"｜新增岗位 {','.join(sorted(added)) or '无'}"
                 f"｜移除岗位 {','.join(sorted(removed)) or '无'}", operator, ts))
        conn.commit()
    finally:
        conn.close()
    log("岗位维护", module,
        f"岗位由 {len(old)} 个调整为 {len(prepared)} 个；新增 {len(set(new_codes) - old_codes)} 个、删除 {len(removed)} 个",
        operator)
    return get_module_posts(module)


def get_module_post_versions(module: str | None = None, limit: int = 50) -> list[dict]:
    conn = connect()
    try:
        if module:
            rows = conn.execute("SELECT * FROM module_post_versions WHERE module = ? ORDER BY id DESC LIMIT ?",
                                (module.upper(), limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM module_post_versions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]
