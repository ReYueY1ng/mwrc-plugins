"""CustomUIThrottle server plugin — 接收客机上报的 CustomUI 消息统计。

客机插件每 stats_report_interval_s 秒上报一条 type=customui_stats 消息:
  { total, passed, dropped_dup, dropped_rate, by_task }

本插件订阅该事件, 打印摘要并累积总量。
"""

from __future__ import annotations

from typing import Any

from mwrc.api import BasePlugin, logger, subscribe, unsubscribe


class CustomUIThrottle(BasePlugin):
    name = "CustomUIThrottle"

    def on_enable(self) -> None:
        self.totals: dict[str, int] = {
            "total": 0,
            "passed": 0,
            "dropped_dup": 0,
            "dropped_rate": 0,
        }
        subscribe("customui_stats", self.on_customui_stats)
        logger.info("[CustomUIThrottle] subscribed customui_stats")

    def on_disable(self) -> None:
        for handle in list(self.subs):
            unsubscribe(handle)

    def on_unload(self) -> None:
        self.on_disable()

    def on_customui_stats(self, data: dict[str, Any]) -> None:
        try:
            total = int(data.get("total", 0))
            passed = int(data.get("passed", 0))
            dup = int(data.get("dropped_dup", 0))
            rate = int(data.get("dropped_rate", 0))
            by_task = data.get("by_task", "")

            for key, val in (
                ("total", total),
                ("passed", passed),
                ("dropped_dup", dup),
                ("dropped_rate", rate),
            ):
                self.totals[key] = self.totals.get(key, 0) + val

            dropped = dup + rate
            pct = (dropped / total * 100.0) if total else 0.0
            cum_dropped = self.totals["dropped_dup"] + self.totals["dropped_rate"]
            logger.info(
                f"[CustomUIThrottle] window: total={total} passed={passed} "
                f"dropped={dropped} ({pct:.1f}%) | "
                f"cum: total={self.totals['total']} dropped={cum_dropped} "
                f"| by_task: {by_task}"
            )
        except Exception:
            logger.exception("[CustomUIThrottle] failed to handle stats")
