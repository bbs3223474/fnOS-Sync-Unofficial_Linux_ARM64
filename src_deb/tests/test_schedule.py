"""调度规则单元测试。"""

from __future__ import annotations

import unittest

from support import PROJECT_ROOT, SRC  # noqa: F401

from fnos_sync import schedule


class ScheduleTests(unittest.TestCase):
    def test_default_rule(self) -> None:
        rules = schedule.default_rules()
        self.assertEqual(rules[0]["idle_minutes"], 5)
        self.assertEqual(rules[0]["interval_minutes"], 60)

    def test_wait_until_idle_threshold(self) -> None:
        rules = schedule.default_rules()
        self.assertFalse(schedule.is_due(rules, 1000.0, 0, 1000.0 + 299))
        self.assertTrue(schedule.is_due(rules, 1000.0, 0, 1000.0 + 300))

    def test_interval_after_first_sync(self) -> None:
        rules = schedule.default_rules()
        # 空闲 5 分钟已同步一次；再过 59 分钟不应触发
        self.assertFalse(schedule.is_due(rules, 1000.0, 1, 1000.0 + 64 * 60))
        self.assertTrue(schedule.is_due(rules, 1000.0, 1, 1000.0 + 65 * 60))

    def test_multiple_rules(self) -> None:
        rules = [
            {"idle_minutes": 5, "interval_minutes": 60},
            {"idle_minutes": 30, "interval_minutes": 120},
        ]
        # 空闲 30 分钟时第二条生效，但 5 分钟时的那次同步已算过一次
        self.assertFalse(schedule.is_due(rules, 1000.0, 1, 1000.0 + 30 * 60))
        self.assertTrue(schedule.is_due(rules, 1000.0, 1, 1000.0 + 150 * 60))
        self.assertTrue(schedule.is_due(rules, 1000.0, 2, 1000.0 + 270 * 60))

    def test_validation_order(self) -> None:
        bad = [
            {"idle_minutes": 30, "interval_minutes": 60},
            {"idle_minutes": 5, "interval_minutes": 120},
        ]
        errors = schedule.validate(bad)
        self.assertTrue(errors)
        good = [
            {"idle_minutes": 5, "interval_minutes": 60},
            {"idle_minutes": 30, "interval_minutes": 120},
        ]
        self.assertEqual(schedule.validate(good), [])

    def test_parse_strings(self) -> None:
        rules = schedule.normalize(["5:60", "30:120"])
        self.assertEqual(rules[1]["idle_minutes"], 30)
        self.assertEqual(rules[1]["interval_minutes"], 120)

    def test_format(self) -> None:
        text = schedule.format_rules([{"idle_minutes": 5, "interval_minutes": 60}])
        self.assertIn("空闲 5 分钟后每 60 分钟", text)


if __name__ == "__main__":
    unittest.main()
