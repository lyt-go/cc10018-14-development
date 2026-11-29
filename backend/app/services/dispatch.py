"""赤潮派查续办领域服务。

承载赤潮预警 → 污染源排查 的跨模块派查流程，独立于 18 个通用业务模块：

- 值班员在赤潮记录上提交派查单，同一事件幂等，断线重试只恢复原编号；
- 污染源排查按相同海域与事件身份受理，生成可确认的排查记录与现场回执；
- 已消散且未受理的事件不得受理进入在查，受理后留存实际接手人；
- 一次事件的一次派查只能有一份现场有效受理，跨海域/冒领编号一律拒绝。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

DISPATCH_TABLE = "dispatch_orders"

# 派查单状态：待受理（值班员已发单，现场尚未接手）→ 已受理（现场已接手）
ORDER_PENDING = "待受理"
ORDER_ACCEPTED = "已受理"

# 赤潮事件仍可派查/受理的活跃状态；已消散事件只允许对“已受理”的派查继续调查。
ACTIVE_EVENT_STATUSES = ("已发现", "已上报", "持续中")


class DispatchService:
    TABLE = DISPATCH_TABLE

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _rows(self) -> list[dict[str, Any]]:
        return store.process_rows(self.TABLE)

    def _now(self) -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _today(self) -> str:
        return datetime.now().strftime("%Y%m%d")

    def _next_dispatch_no(self) -> str:
        seq = len(self._rows()) + 1
        return f"PC-{self._today()}-{seq:03d}"

    def _find_order_by_id(self, order_id: int) -> dict[str, Any] | None:
        for row in self._rows():
            if int(row.get("id", 0)) == order_id:
                return row
        return None

    def _find_order_by_event(self, red_tide_id: int) -> dict[str, Any] | None:
        for row in self._rows():
            if int(row.get("red_tide_id", 0)) == red_tide_id:
                return row
        return None

    def _find_order_by_no(self, dispatch_no: str) -> dict[str, Any] | None:
        for row in self._rows():
            if row.get("dispatch_no") == dispatch_no:
                return row
        return None

    def _get_red_tide_event(self, red_tide_id: int) -> dict[str, Any] | None:
        return store.find("red_tide_alert", red_tide_id)

    def _public_view(self, order: dict[str, Any]) -> dict[str, Any]:
        """派查单视图：补充事件当前状态与恢复指引，供值班页/排查页直接展示。"""
        event = self._get_red_tide_event(int(order["red_tide_id"]))
        event_status = event.get("status") if event else "事件已归档"
        accepted = bool(order.get("accepted"))
        pollution = (
            store.find("pollution_source", int(order["pollution_id"]))
            if order.get("pollution_id")
            else None
        )
        batch_closed = bool(pollution and pollution.get("closed"))
        if accepted:
            guidance = "现场已接手并出具回执，应继续完成调查，请勿重复派单或重复受理。"
            available_action = "continue_investigation"
        elif event_status == "已消散":
            guidance = "派查申请尚未受理且事件已消散，现场不得再接手进入在查，无需重发派查单。"
            available_action = "none"
        else:
            guidance = "派查申请尚未受理，请等待相同海域现场按派查编号接手；重试只会恢复同一编号。"
            available_action = "wait_acceptance"
        return {
            **order,
            "event_status": event_status,
            "accepted": accepted,
            "batch_closed": batch_closed,
            "guidance": guidance,
            "available_action": available_action,
        }

    # ------------------------------------------------------------------
    # 值班员：提交派查单（幂等）
    # ------------------------------------------------------------------
    def submit_dispatch(
        self, red_tide_id: int, submitted_by: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """按赤潮事件提交派查单。

        幂等键为赤潮事件身份：同一事件重复提交（含断线重试）一律返回原派查单，
        绝不会为重发另开一件有效派查。
        """
        event = self._get_red_tide_event(red_tide_id)
        if event is None:
            return None, f"赤潮记录 {red_tide_id} 不存在或已归档，无法派查"

        existing = self._find_order_by_event(red_tide_id)
        if existing is not None:
            return self._public_view(existing), (
                f"赤潮事件 {red_tide_id} 已存在派查单 {existing['dispatch_no']}，"
                "重试只恢复原编号，未另开新派查"
            )

        order = {
            "id": len(self._rows()) + 1,
            "dispatch_no": self._next_dispatch_no(),
            "red_tide_id": red_tide_id,
            "sea_area": str(event.get("发生海域", "")).strip(),
            "algae": event.get("优势藻种", ""),
            "event_status_snapshot": event.get("status", ""),
            "status": ORDER_PENDING,
            "submitted_by": submitted_by or event.get("记录人") or "值班员",
            "created_at": self._now(),
            "accepted": False,
            "accepted_at": None,
            "accepted_by": None,
            "pollution_id": None,
            "receipt_no": None,
            "remark": None,
        }
        self._rows().append(order)
        return self._public_view(order), f"派查单 {order['dispatch_no']} 已提交，等待污染源排查现场受理"

    # ------------------------------------------------------------------
    # 现场：受理派查单
    # ------------------------------------------------------------------
    def accept_dispatch(
        self, dispatch_no: str, accepted_by: str, sea_area: str | None = None
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
        """污染源排查现场按派查编号受理。

        校验：编号存在且未受理；受理海域必须与派查单海域完全一致；
        已消散且未受理的事件不得跳级进入在查。
        受理成功后建立带事件身份的排查记录并出具现场回执，回执信息长期留存。
        """
        accepted_by = (accepted_by or "").strip()
        if not accepted_by:
            return None, None, "受理必须填写实际接手人"

        order = self._find_order_by_no(dispatch_no)
        if order is None:
            return None, None, f"派查单 {dispatch_no} 不存在，禁止冒领编号受理"

        if order.get("accepted"):
            # 一次派查只能有一份现场有效受理：重复受理回原回执，不再建第二条排查记录。
            existing_pollution = store.find(
                "pollution_source", int(order["pollution_id"])
            ) if order.get("pollution_id") else None
            return self._public_view(order), existing_pollution, (
                f"派查单 {dispatch_no} 已由 {order.get('accepted_by')} 受理"
                f"（回执 {order.get('receipt_no')}），不得重复接手"
            )

        # 海域校验：不同海域不得接手；显式传入海域时必须与派查单海域完全一致。
        if sea_area is not None and str(sea_area).strip() != str(order.get("sea_area", "")):
            return None, None, (
                f"海域不符：派查单 {dispatch_no} 属于「{order.get('sea_area')}」，"
                f"「{sea_area}」不得接手"
            )

        event = self._get_red_tide_event(int(order["red_tide_id"]))
        if event is None:
            return None, None, f"派查单 {dispatch_no} 关联的赤潮事件已归档，无法受理"
        if event.get("status") not in ACTIVE_EVENT_STATUSES:
            return None, None, (
                f"赤潮事件 {order['red_tide_id']} 状态为「{event.get('status')}」且派查尚未受理，"
                "不得跳级进入在查"
            )

        # 延迟导入避免服务注册阶段的循环依赖。
        from app.services import service_for

        pollution_service = service_for("pollution_source")
        pollution_row, error = pollution_service.create_dispatch_investigation(
            order=order, event=event, accepted_by=accepted_by, accepted_at=self._now()
        )
        if pollution_row is None:
            return None, None, error

        receipt_no = str(order["dispatch_no"]).replace("PC-", "HZ-", 1)
        order.update({
            "status": ORDER_ACCEPTED,
            "accepted": True,
            "accepted_at": self._now(),
            "accepted_by": accepted_by,
            "pollution_id": pollution_row["id"],
            "receipt_no": receipt_no,
        })
        pollution_row.update({
            "dispatch_no": order["dispatch_no"],
            "red_tide_id": order["red_tide_id"],
            "receipt_no": receipt_no,
            "accepted_by": accepted_by,
        })
        return self._public_view(order), pollution_row, (
            f"现场已接手派查单 {dispatch_no}，排查记录 #{pollution_row['id']} 进入排查中，"
            f"回执编号 {receipt_no}"
        )

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_order_by_id(self, order_id: int) -> dict[str, Any] | None:
        order = self._find_order_by_id(order_id)
        return self._public_view(order) if order else None

    def get_order_by_event(self, red_tide_id: int) -> dict[str, Any] | None:
        order = self._find_order_by_event(red_tide_id)
        return self._public_view(order) if order else None

    def list_orders(self, status: str | None = None) -> list[dict[str, Any]]:
        rows = self._rows()
        if status:
            rows = [row for row in rows if row.get("status") == status]
        return [self._public_view(row) for row in rows]


dispatch_service = DispatchService()
