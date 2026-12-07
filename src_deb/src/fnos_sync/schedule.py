"""同步调度规则。

每条规则表示：本地连续空闲达到 ``idle_minutes`` 后，每 ``interval_minutes``
检查/同步一次远端。规则按空闲时长从小到大排列，新增规则的两个时间都不能
短于上一条规则。

同步时刻从“最后一次活动”（手动同步、本地变更触发同步）开始计算：
    idle, idle + interval, idle + 2*interval, ...
这样多条规则可以表达“空闲越久、检查越稀疏”的退避策略。
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

DEFAULT_RULES: List[Dict[str, int]] = [{"idle_minutes": 5, "interval_minutes": 60}]

MIN_IDLE = 1
MAX_IDLE = 7 * 24 * 60
MIN_INTERVAL = 1
MAX_INTERVAL = 7 * 24 * 60
MAX_RULES = 10


def default_rules() -> List[Dict[str, int]]:
    return [dict(item) for item in DEFAULT_RULES]


def normalize(rules: Optional[Iterable]) -> List[Dict[str, int]]:
    """把配置中的规则规范成 ``[{"idle_minutes": int, "interval_minutes": int}]``。"""
    result: List[Dict[str, int]] = []
    for item in rules or []:
        if isinstance(item, str):
            parts = item.replace("：", ":").split(":")
            if len(parts) != 2:
                continue
            idle, interval = parts
        elif isinstance(item, dict):
            idle = item.get("idle_minutes")
            interval = item.get("interval_minutes")
        else:
            continue
        try:
            idle_i = int(idle)
            interval_i = int(interval)
        except (TypeError, ValueError):
            continue
        if idle_i <= 0 or interval_i <= 0:
            continue
        result.append({"idle_minutes": idle_i, "interval_minutes": interval_i})
    return result or default_rules()


def validate(rules: Iterable) -> List[str]:
    items = normalize(rules)
    errors: List[str] = []
    if not items:
        errors.append("至少需要一条调度规则")
        return errors
    if len(items) > MAX_RULES:
        errors.append("调度规则最多 %d 条" % MAX_RULES)
    previous_idle = 0
    previous_interval = 0
    for index, rule in enumerate(items, 1):
        idle = rule["idle_minutes"]
        interval = rule["interval_minutes"]
        if not (MIN_IDLE <= idle <= MAX_IDLE):
            errors.append("第 %d 条规则的空闲时长需在 %d–%d 分钟之间" % (index, MIN_IDLE, MAX_IDLE))
        if not (MIN_INTERVAL <= interval <= MAX_INTERVAL):
            errors.append("第 %d 条规则的间隔需在 %d–%d 分钟之间" % (index, MIN_INTERVAL, MAX_INTERVAL))
        if index > 1:
            if idle < previous_idle:
                errors.append("第 %d 条规则的空闲时长不能短于上一条" % index)
            if interval < previous_interval:
                errors.append("第 %d 条规则的间隔不能短于上一条" % index)
        previous_idle = idle
        previous_interval = interval
    return errors


def select_rule(rules: Iterable, idle_seconds: float) -> Optional[Dict[str, int]]:
    """返回当前空闲时长适用的规则（空闲阈值最大且不超过当前空闲时长）。"""
    idle_minutes = max(0.0, float(idle_seconds)) / 60.0
    selected = None
    for rule in normalize(rules):
        if rule["idle_minutes"] <= idle_minutes:
            selected = rule
    return selected


def expected_count(rules: Iterable, idle_seconds: float) -> Tuple[Optional[Dict[str, int]], int]:
    """按当前空闲时长，计算从上次活动起应执行的自动同步次数。"""
    rule = select_rule(rules, idle_seconds)
    if rule is None:
        return None, 0
    idle_minutes = max(0.0, float(idle_seconds)) / 60.0
    if idle_minutes < rule["idle_minutes"]:
        return rule, 0
    extra = idle_minutes - rule["idle_minutes"]
    return rule, 1 + int(extra // rule["interval_minutes"])


def is_due(rules: Iterable, last_activity: float, auto_synced: int, now: float) -> bool:
    if not last_activity:
        return False
    if now <= last_activity:
        return False
    _rule, expected = expected_count(rules, now - last_activity)
    return expected > max(0, int(auto_synced or 0))


def next_due_at(rules: Iterable, last_activity: float, auto_synced: int, now: float) -> Optional[float]:
    """估算下一次自动同步的时间戳（仅用于界面展示）。"""
    if not last_activity:
        return None
    idle = max(0.0, now - last_activity)
    rule, expected = expected_count(rules, idle)
    if rule is None:
        return None
    if expected > max(0, int(auto_synced or 0)):
        return now
    index = max(0, int(auto_synced or 0))
    return last_activity + (rule["idle_minutes"] + index * rule["interval_minutes"]) * 60.0


def format_rules(rules: Iterable) -> str:
    items = normalize(rules)
    return "；".join(
        "空闲 %d 分钟后每 %d 分钟" % (item["idle_minutes"], item["interval_minutes"]) for item in items
    )
