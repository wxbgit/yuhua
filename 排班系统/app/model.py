"""雨花药房自动排班系统 —— 领域模型常量

严格对应《雨花药房自动排班系统需求文档 V1.1》第 2、3 章：
- 5 个部门/模块，27 个岗位，每岗每日需求 1 人
- 参数全部参数化，不硬编码在业务逻辑中
"""
from __future__ import annotations

APP_NAME = "雨花药房自动排班系统"
APP_VERSION = "1.1.0"

# ---------------------------------------------------------------- 模块（部门）
MODULES = {
    "MZ": {
        "code": "MZ",
        "name": "门诊药房",
        "batch": "第一批",
        "open_rule": "周一至周六开放，周日休息；遇调休上班的周日按工作日排班",
    },
    "ZY": {
        "code": "ZY",
        "name": "住院药房（配置中心）",
        "batch": "第一批",
        "open_rule": "周一至周五 11 岗全开放；周六、周日按住院人数半数排班",
    },
    "JZ": {
        "code": "JZ",
        "name": "急诊药房",
        "batch": "第二批",
        "open_rule": "24 小时开放，三班滚班（大夜→小夜）",
    },
    "SZ": {
        "code": "SZ",
        "name": "生殖药房",
        "batch": "第二批",
        "open_rule": "无人模式 24 小时开放，岗位按工作日排班",
    },
    "KF": {
        "code": "KF",
        "name": "库房",
        "batch": "第二批",
        "open_rule": "周一至周五开放，周六周日双休",
    },
}

# ---------------------------------------------------------------- 岗位 / 班次
# shift_kind: day=白班, evening=小夜, night=大夜（用于统计与休息链校验）
POSTS = {
    "MZ": [
        {"code": "MZ-HD1", "name": "门诊核对1", "time": "7:30-11:30,12:00-15:00", "priority": 1, "shift_kind": "day"},
        {"code": "MZ-HD2", "name": "门诊核对2", "time": "8:00-12:00,14:00-17:00", "priority": 2, "shift_kind": "day"},
        {"code": "MZ-HD3", "name": "门诊核对3", "time": "9:00-12:00,15:00-19:00", "priority": 3, "shift_kind": "day"},
        {"code": "MZ-DP1", "name": "门诊调配1", "time": "7:30-11:30,12:00-15:00", "priority": 4, "shift_kind": "day"},
        {"code": "MZ-ZX", "name": "药物咨询", "time": "8:00-12:00,14:00-17:00", "priority": 5, "shift_kind": "day"},
        {"code": "MZ-JD1", "name": "门诊机动1", "time": "8:00-12:00,14:00-17:00", "priority": 6, "shift_kind": "day"},
        {"code": "MZ-JD2", "name": "门诊机动2", "time": "9:00-12:00,15:00-19:00", "priority": 7, "shift_kind": "day"},
        {"code": "MZ-ZZ", "name": "机动兼组长", "time": "8:00-12:00,14:00-17:00", "priority": 8, "shift_kind": "day"},
    ],
    "ZY": [
        {"code": "ZY-HD2", "name": "住院核对2", "time": "8:00-12:00,14:00-17:00", "priority": 1, "shift_kind": "day"},
        {"code": "ZY-DP2", "name": "住院调配2", "time": "8:00-12:00,14:00-17:00", "priority": 2, "shift_kind": "day"},
        {"code": "ZY-HD4", "name": "住院核对4", "time": "8:00-12:00,14:00-17:00", "priority": 3, "shift_kind": "day"},
        {"code": "ZY-DP4", "name": "住院调配4", "time": "8:00-12:00,14:00-17:00", "priority": 4, "shift_kind": "day"},
        {"code": "ZY-HD1", "name": "住院核对1", "time": "7:00-11:00,11:30-14:30", "priority": 5, "shift_kind": "day"},
        {"code": "ZY-DP1", "name": "住院调配1", "time": "7:00-11:00,11:30-14:30", "priority": 6, "shift_kind": "day"},
        {"code": "ZY-HD3", "name": "住院核对3", "time": "16:30-22:00", "priority": 7, "shift_kind": "mid"},
        {"code": "ZY-DP3", "name": "住院调配3", "time": "9:30-12:00,16:00-20:00", "priority": 8, "shift_kind": "day"},
        {"code": "ZY-PJ", "name": "片剂发药", "time": "8:00-12:00,14:00-17:00", "priority": 9, "shift_kind": "day"},
        {"code": "ZY-SM", "name": "手麻", "time": "8:00-12:00,14:00-17:00", "priority": 10, "shift_kind": "day"},
        {"code": "ZY-ZZ", "name": "机动兼组长", "time": "8:00-12:00,14:00-17:00", "priority": 11, "shift_kind": "day"},
    ],
    "JZ": [
        {"code": "JZ-JB", "name": "急白", "time": "8:00-16:00", "priority": 1, "shift_kind": "day"},
        {"code": "JZ-DY", "name": "大夜", "time": "24:00-8:00", "priority": 2, "shift_kind": "night"},
        {"code": "JZ-XY", "name": "小夜", "time": "16:00-24:00", "priority": 3, "shift_kind": "evening"},
    ],
    "SZ": [
        {"code": "SZ-HD", "name": "生殖核对", "time": "8:00-12:00,14:00-17:00", "priority": 1, "shift_kind": "day"},
        {"code": "SZ-DP", "name": "生殖调配", "time": "8:00-12:00,14:00-17:00", "priority": 2, "shift_kind": "day"},
    ],
    "KF": [
        {"code": "KF-BK", "name": "本院库管", "time": "8:00-12:00,14:00-17:00", "priority": 1, "shift_kind": "day"},
        {"code": "KF-K1", "name": "库管1", "time": "8:00-12:00,14:00-17:00", "priority": 2, "shift_kind": "day"},
        {"code": "KF-K2", "name": "库管2", "time": "8:00-12:00,14:00-17:00", "priority": 3, "shift_kind": "day"},
    ],
}

POST_INDEX = {p["code"]: {**p, "module": m} for m, lst in POSTS.items() for p in lst}
ALL_POST_CODES = list(POST_INDEX.keys())


def modules_post_codes(module_code: str) -> list[str]:
    return [p["code"] for p in POSTS.get(module_code, [])]


# ---------------------------------------------------------------- 参数默认值
# 对应需求文档第 2 章"关键参数配置表"，全部可在界面修改
DEFAULT_PARAMS = [
    {"key": "min_rest_days_per_year", "name": "每人每年基础应休天数（不含年假）", "value": 122, "type": "int", "editable": 1,
     "unit": "天", "group": "休息约束",
     "note": "排班硬约束；实际应休=本值+人员信息表中的年假天数，再按模拟区间折算（区间在岗天数/365），且不低于区间内周六日+法定节假日之和；修改后所有排班与统计立即重算并留痕"},
    {"key": "legal_holiday_days", "name": "法定节假日天数", "value": 13, "type": "int", "editable": 1,
     "unit": "天", "group": "节假日", "note": "按年度节假日日历配置，逐年可调"},
    {"key": "holiday_streak_max_rest", "name": "节假日连休最大化休息", "value": True, "type": "bool", "editable": 1,
     "unit": "", "group": "节假日", "note": "连休区间内最大化安排休息，优先满足休息不足人员"},
    {"key": "adjusted_workday_as_workday", "name": "调休上班日按正常工作日排班", "value": True, "type": "bool", "editable": 1,
     "unit": "", "group": "节假日", "note": "被调休占用的周六周日按正常工作日生成岗位需求"},
    {"key": "rest_days_after_evening_shift", "name": "小夜班后休息天数", "value": 2, "type": "int", "editable": 1,
     "unit": "天", "group": "夜班休息链", "note": "小夜班结束后连续休息 N 个自然日"},
    {"key": "rest_after_night_shift", "name": "大夜班次日白天硬性休息", "value": True, "type": "bool", "editable": 1,
     "unit": "", "group": "夜班休息链", "note": "大夜班结束后次日白天不安排任何白班"},
    {"key": "night_shift_no_other_shift", "name": "夜班当天不排其他班次", "value": True, "type": "bool", "editable": 0,
     "unit": "", "group": "夜班休息链", "note": "硬性规则，不可关闭"},
    {"key": "max_shift_per_day", "name": "每人每日最多班次数", "value": 1, "type": "int", "editable": 0,
     "unit": "个", "group": "一人一岗", "note": "硬性规则，不允许一人同日兼任多个岗位"},
    {"key": "weekend_inpatient_ratio", "name": "住院药房周末上班人数规则", "value": 0.5, "type": "float", "editable": 1,
     "unit": "×住院人数", "group": "住院药房", "note": "周末上班人数 = 当日在院住院人数 × 该比例"},
    {"key": "weekend_inpatient_count", "name": "周末在院住院人数（模拟值）", "value": 10, "type": "int", "editable": 1,
     "unit": "人", "group": "住院药房", "note": "用于推算周末上班人数，可由住院人数日报表导入"},
    {"key": "weekend_rounding", "name": "周末人数取整方式", "value": "floor", "type": "enum", "editable": 1,
     "unit": "", "group": "住院药房", "note": "floor=向下取整 / round=四舍五入 / ceil=向上取整", "options": ["floor", "round", "ceil"]},
    {"key": "weekend_min_staff", "name": "周末最低上班人数", "value": 1, "type": "int", "editable": 1,
     "unit": "人", "group": "住院药房", "note": "计算人数低于该阈值时按阈值排班"},
    {"key": "holiday_inpatient_staff", "name": "法定节假日住院药房在岗人数", "value": 5, "type": "int", "editable": 1,
     "unit": "人", "group": "住院药房", "note": "模拟排班时可直接修改节假日期间在岗人数"},
    {"key": "outpatient_holiday_open", "name": "门诊法定节假日开放", "value": False, "type": "bool", "editable": 1,
     "unit": "", "group": "门诊药房", "note": "关闭时法定节假日安排休息（连休最大化休息）"},
    {"key": "max_consecutive_work_days", "name": "连续上班最长天数", "value": 6, "type": "int", "editable": 1,
     "unit": "天", "group": "休息约束", "note": "劳动法口径，不允许连续 7 天及以上上班"},
    {"key": "min_monthly_rest_days", "name": "每月每人不低于休息天数（整月口径）", "value": 8, "type": "int", "editable": 1,
     "unit": "天", "group": "休息约束", "note": "按整月口径；模拟区间不足整月时按「区间内该月天数/该月自然天数」等比折算，并保证每人至少 1 天可排"},
    {"key": "annual_leave_source", "name": "年假天数来源", "value": "人员表", "type": "text", "editable": 1,
     "unit": "", "group": "年假", "note": "以人员表中每人的休假天数为准，支持单人编辑"},
    {"key": "prorate_rounding", "name": "应休折算取整方式", "value": "ceil", "type": "enum", "editable": 1,
     "unit": "", "group": "年假", "note": "用于应休区间折算与月度休息下限折算：ceil=向上取整 / round=四舍五入 / floor=向下取整", "options": ["ceil", "round", "floor"]},
    {"key": "fairness_weight_night", "name": "公平性权重-夜班", "value": 1.0, "type": "float", "editable": 1,
     "unit": "", "group": "公平性", "note": "年度夜班次数均衡权重"},
    {"key": "fairness_weight_weekend", "name": "公平性权重-周末班", "value": 1.0, "type": "float", "editable": 1,
     "unit": "", "group": "公平性", "note": "年度周末班次数均衡权重"},
    {"key": "fairness_weight_holiday", "name": "公平性权重-节假日班", "value": 1.0, "type": "float", "editable": 1,
     "unit": "", "group": "公平性", "note": "年度法定节假日值班次数均衡权重"},
    # ---- 轮转方向（一期：界面可视化配置 + 引擎软偏好；硬排顺序开关可随时关闭）
    # 注意：这 3 个参数不在常规参数行中渲染，统一由参数页底部「轮转方向配置」区块维护
    {"key": "rotation_enabled", "name": "启用轮转方向", "value": False, "type": "bool", "editable": 1,
     "unit": "", "group": "轮转方向",
     "note": "开启后按「部门链 + 部门内班次顺序」引导排班，默认软偏好（打分加权）"},
    {"key": "rotation_chain", "name": "轮转方向配置（部门链与班次顺序）", "value": '{"order":[],"shifts":{}}',
     "type": "text", "editable": 1, "unit": "", "group": "轮转方向",
     "note": "JSON：order=部门链顺序，shifts=各科室班次（岗位）顺序，首项为首班、末项为末班；仅由参数页底部「轮转方向配置」区块可视化维护"},
    {"key": "rotation_hard_mode", "name": "轮转硬排顺序", "value": False, "type": "bool", "editable": 1,
     "unit": "", "group": "轮转方向",
     "note": "开启后按部门链顺序与部门内班次顺序强制推进，排不出的格子留空并高亮告警；关闭时回到软偏好（仅打分加权）"},
]

PARAM_INDEX = {p["key"]: p for p in DEFAULT_PARAMS}


# ---------------------------------------------------------------- 模拟人员数据
# 第 3.2 节：24 人，年假 5 天 18 人 / 10 天 2 人 / 14 天 2 人 / 15 天 2 人，年假总量 168 天
# 资质分布：药师 11、主管药师 4、副主任药师 1、执业药师 1、第三方 7
_LEAVE = {3: 10, 9: 10, 5: 14, 11: 14, 4: 15, 10: 15}
_TITLE = {
    4: "副主任药师", 5: "执业药师",
    3: "主管药师", 9: "主管药师", 21: "主管药师", 22: "主管药师",
    10: "第三方人员", 11: "第三方人员", 15: "第三方人员", 16: "第三方人员",
    17: "第三方人员", 23: "第三方人员", 24: "第三方人员",
}
# 参与本期灰度的 17 人：药师1-药师17，共同承担门诊 + 住院滚班
_ROLLING = list(range(1, 18))


def build_default_staff() -> list[dict]:
    """生成需求文档口径的 24 名模拟人员。"""
    mz_zy = modules_post_codes("MZ") + modules_post_codes("ZY")
    others = modules_post_codes("JZ") + modules_post_codes("SZ") + modules_post_codes("KF")
    staff = []
    for i in range(1, 25):
        code = f"药师{i}"
        title = _TITLE.get(i, "药师")
        is_third = 1 if title == "第三方人员" else 0
        if i in _ROLLING:
            modules = ["MZ", "ZY"]
            posts = list(mz_zy)
            hire = "2026-10-01" if i == 17 else "2019-01-01"   # 药师17 为入职不满一年的新员工，用于验证年假折算
        else:
            modules = ["JZ", "SZ", "KF"]
            posts = list(others)
            hire = "2019-01-01"
        staff.append({
            "code": code, "name": code, "title": title, "is_third_party": is_third,
            "annual_leave_days": _LEAVE.get(i, 5), "hire_date": hire, "leave_date": "",
            "modules": modules, "posts": posts, "active": 1,
        })
    return staff
