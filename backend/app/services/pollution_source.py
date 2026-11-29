"""污染源排查领域服务：在通用骨架上承载赤潮派查的受理、回执留存与批次关闭。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 派查受理/回执字段：写入后只能随派查流程更新，通用动作和批次关闭都不得清除。
RECEIPT_FIELDS = ("dispatch_no", "red_tide_id", "receipt_no", "accepted_by", "accepted_at")


class PollutionSourceService(BaseModuleService):
    MODULE = "pollution_source"
    ENTITY = "排查记录"
    OPERATION_TERM = "开始排查"
    LIST_FIELDS = ["排查区域", "污染类型", "疑似来源", "污染程度", "排查人员", "排查日期", "排查状态", "备注说明"]
    REQUIRED_FIELDS = ["排查区域", "污染类型", "疑似来源"]
    STATUS_ORDER = ["待排查", "排查中", "已提交", "已确认"]
    ACTION_RULES = {"开始排查": "排查中", "提交结果": "已提交", "确认来源": "已确认"}
    NEGATIVE_ACTIONS = []

    def create_dispatch_investigation(
        self,
        *,
        order: dict[str, Any],
        event: dict[str, Any],
        accepted_by: str,
        accepted_at: str,
    ) -> tuple[dict[str, Any] | None, str]:
        """按相同海域与赤潮事件身份建立可确认的排查记录。

        一条派查单只受理一次，调用方（DispatchService）已做幂等与海域校验；
        此处固化事件身份与派查编号，保证后续无法被同海域其他赤潮事件冒领。
        """
        rows = store.rows(self.MODULE)
        # 双保险：若该派查编号已生成过排查记录，直接返回原记录，绝不另开一件。
        for row in rows:
            if row.get("dispatch_no") == order.get("dispatch_no"):
                return row, ""

        entry: dict[str, Any] = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "排查区域": order.get("sea_area", ""),
            "污染类型": "赤潮派查",
            "疑似来源": f"赤潮（{event.get('优势藻种', '')}）关联污染源待核定",
            "污染程度": "待核定",
            "排查人员": accepted_by,
            "排查日期": accepted_at[:10] or datetime.now().strftime("%Y-%m-%d"),
            "排查状态": "排查中",
            "备注说明": (
                f"由赤潮事件 #{event.get('id')} 派查单 {order.get('dispatch_no')} 转办，"
                "现场已接手，需继续调查"
            ),
            "status": "排查中",
            "pending": True,
            "abnormal": False,
            # 派查身份与回执字段
            "dispatch_no": order.get("dispatch_no"),
            "red_tide_id": event.get("id"),
            "receipt_no": None,
            "accepted_by": accepted_by,
            "accepted_at": accepted_at,
            "closed": False,
            "closed_at": None,
            "closed_note": None,
        }
        rows.append(entry)
        return entry, ""

    def close_dispatch_batch(
        self, entry_id: int, note: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """关闭异常批次：派查受理记录走到终态，但现场回执必须原样保留。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if not entry.get("dispatch_no"):
            return None, f"排查记录 {entry_id} 不是赤潮派查受理记录，不能按派查批次关闭"

        receipt_snapshot = {field: entry.get(field) for field in RECEIPT_FIELDS}
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = True
        entry["排查状态"] = "已确认"
        entry["closed"] = True
        entry["closed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry["closed_note"] = note or "异常批次关闭，现场受理回执留存"
        # 显式回写，确保关闭流程不丢失任何受理证据。
        entry.update(receipt_snapshot)
        return entry, (
            f"派查批次（派查单 {entry['dispatch_no']}）已关闭，"
            f"现场回执 {entry.get('receipt_no')} 与接手人 {entry.get('accepted_by')} 已留存"
        )

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """通用状态流转：派查受理字段（派查编号、回执、接手人）始终保留。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is not None and entry.get("dispatch_no"):
            receipt_snapshot = {field: entry.get(field) for field in RECEIPT_FIELDS}
            result, message = super().run_action(entry_id, action)
            if result is not None:
                result.update(receipt_snapshot)
            return result, message
        return super().run_action(entry_id, action)
