"""赤潮派查续办集成测试。

覆盖业务约束：
1. 值班员从赤潮记录提交派查单，刷新后可查现场是否接手；
2. 污染源排查按相同海域与事件身份建立可确认的排查记录并出具现场回执；
3. 关闭异常批次后回执（接手人、派查编号、回执编号）仍留存；
4. 已消散且未受理的事件不得跳级进入在查；已受理的现场排查留存实际接手人；
5. 同海域其他赤潮事件不得冒领派查编号，不同海域不得接手；
6. 提交中断重试只恢复原编号，不另开有效派查；
7. 派查后事件被另一班确认消散的冲突下，恢复页能区分“继续调查/尚未受理”；
8. 一次派查只能有一份现场有效受理。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.seed import SEED_ROWS
from app.store import store

client = TestClient(app)


@pytest.fixture(autouse=True)
def reset_store():
    """每个用例前把内存仓库恢复成种子状态，保证派查流程互不串扰。"""
    for name, rows in SEED_ROWS.items():
        store.rows(name)[:] = [dict(row) for row in rows]
    # 清空跨模块流程表（派查单）。
    store._process_tables.clear()
    yield


def _submit(red_tide_id: int, submitted_by: str | None = None) -> dict:
    resp = client.post(
        "/api/red-tide/dispatch",
        json={"red_tide_id": red_tide_id, **({"submitted_by": submitted_by} if submitted_by else {})},
    )
    assert resp.status_code == 200
    return resp.json()


def _accept(dispatch_no: str, accepted_by: str, sea_area: str | None = None) -> dict:
    payload = {"dispatch_no": dispatch_no, "accepted_by": accepted_by}
    if sea_area is not None:
        payload["sea_area"] = sea_area
    resp = client.post("/api/red-tide/dispatch/accept", json=payload)
    assert resp.status_code == 200
    return resp.json()


# 种子事件：id=2 黄海/持续中，id=3 东海/已上报，id=1 黄海/已消散，
# id=4 南海/已发现，id=5 东海/已消散。
class TestDispatchSubmission:
    def test_submit_from_active_event_creates_pending_order(self):
        result = _submit(2, "值班甲")
        assert result["ok"] is True
        order = result["entry"]
        assert order["dispatch_no"].startswith("PC-")
        assert order["red_tide_id"] == 2
        assert order["sea_area"] == "黄海"
        assert order["status"] == "待受理"
        assert order["accepted"] is False
        assert order["accepted_by"] is None
        assert order["available_action"] == "wait_acceptance"

    def test_submit_nonexistent_event_rejected(self):
        resp = client.post("/api/red-tide/dispatch", json={"red_tide_id": 999})
        body = resp.json()
        assert body["ok"] is False
        assert "不存在" in body["message"]

    def test_retry_returns_same_dispatch_no(self):
        first = _submit(3)
        first_no = first["entry"]["dispatch_no"]
        # 模拟提交中断后的重试：再次提交必须恢复原编号。
        retry = _submit(3)
        assert retry["entry"]["dispatch_no"] == first_no
        assert retry["ok"] is True
        assert "重试只恢复原编号" in retry["message"]
        # 派查清单中该事件只有一件有效派查。
        listing = client.get("/api/red-tide/dispatch").json()
        event_orders = [o for o in listing["items"] if o["red_tide_id"] == 3]
        assert len(event_orders) == 1

    def test_refresh_shows_acceptance_state(self):
        _submit(4)
        before = client.get("/api/red-tide/dispatch/by-event/4").json()
        assert before["dispatched"] is True
        assert before["order"]["accepted"] is False
        no = before["order"]["dispatch_no"]
        _accept(no, "陈现场", "南海")
        after = client.get("/api/red-tide/dispatch/by-event/4").json()
        assert after["order"]["accepted"] is True
        assert after["order"]["accepted_by"] == "陈现场"
        assert after["order"]["status"] == "已受理"


class TestDispatchAcceptance:
    def test_accept_creates_confirmed_investigation_and_receipt(self):
        order = _submit(2)["entry"]
        result = _accept(order["dispatch_no"], "刘污染", "黄海")
        assert result["ok"] is True
        pollution = result["pollution"]
        # 排查记录与派查单同海域、带事件身份。
        assert pollution["排查区域"] == "黄海"
        assert pollution["dispatch_no"] == order["dispatch_no"]
        assert pollution["red_tide_id"] == 2
        assert pollution["status"] == "排查中"
        assert pollution["accepted_by"] == "刘污染"
        # 现场回执
        assert result["order"]["receipt_no"].startswith("HZ-")
        assert result["order"]["pollution_id"] == pollution["id"]

    def test_different_sea_area_cannot_take_over(self):
        order = _submit(3)["entry"]  # 东海
        result = _accept(order["dispatch_no"], "刘污染", "黄海")
        assert result["ok"] is False
        assert "海域不符" in result["message"]
        assert result["order"] is None
        assert result["pollution"] is None
        # 派查单仍待受理，没有产生排查记录。
        view = client.get("/api/red-tide/dispatch/by-event/3").json()
        assert view["order"]["status"] == "待受理"

    def test_fake_dispatch_no_cannot_be_claimed(self):
        result = _accept("PC-NO-SUCH-000", "王现场", "黄海")
        assert result["ok"] is False
        assert "不存在" in result["message"]

    def test_other_event_cannot_claim_existing_dispatch_no(self):
        # 事件3（东海）派查并受理后，事件5（同属东海）不得复用该编号。
        order3 = _submit(3)["entry"]
        _accept(order3["dispatch_no"], "李现场", "东海")
        order5 = _submit(5)["entry"]
        assert order5["dispatch_no"] != order3["dispatch_no"]
        # 用事件5的派查编号去冒充事件3的编号受理，只能命中事件3已受理的回执。
        spoof = _accept(order3["dispatch_no"], "其他人", "东海")
        assert spoof["ok"] is True
        assert "不得重复接手" in spoof["message"]
        assert spoof["order"]["accepted_by"] == "李现场"
        assert spoof["pollution"]["red_tide_id"] == 3

    def test_only_one_valid_acceptance_per_dispatch(self):
        order = _submit(2)["entry"]
        first = _accept(order["dispatch_no"], "刘污染", "黄海")
        assert first["ok"] is True
        pollution_before = client.get(
            f"/api/pollution_source/{first['pollution']['id']}"
        ).json()
        # 再次受理：不允许第二份有效受理，也不新建排查记录。
        second = _accept(order["dispatch_no"], "第二接手人", "黄海")
        assert second["ok"] is True
        assert "已由 刘污染 受理" in second["message"]
        assert second["pollution"]["id"] == pollution_before["id"]
        listing = client.get("/api/pollution_source").json()
        linked = [
            row for row in listing["items"]
            if row.get("dispatch_no") == order["dispatch_no"]
        ]
        assert len(linked) == 1

    def test_acceptor_name_required(self):
        order = _submit(4)["entry"]
        result = _accept(order["dispatch_no"], "   ", "南海")
        assert result["ok"] is False
        assert "实际接手人" in result["message"]


class TestDissipatedEventGuard:
    def test_dissipated_unaccepted_cannot_enter_investigation(self):
        # 事件1 种子即“已消散”，派查后未受理，现场不得接手进入在查。
        order = _submit(1)["entry"]
        result = _accept(order["dispatch_no"], "王现场", "黄海")
        assert result["ok"] is False
        assert "不得跳级进入在查" in result["message"]
        view = client.get("/api/red-tide/dispatch/by-event/1").json()
        assert view["order"]["accepted"] is False
        assert view["order"]["available_action"] == "none"

    def test_conflict_dispatch_then_other_shift_confirms_dissipation(self):
        # 值班员对南海持续/发现事件派查，响应中断期间另一班确认消散。
        order = _submit(4)["entry"]
        client.post("/api/red_tide_alert/4/actions", json={"action": "上报赤潮"})
        client.post("/api/red_tide_alert/4/actions", json={"action": "确认消散"})
        # 恢复页面：申请尚未受理，避免现场再接一单。
        view = client.get("/api/red-tide/dispatch/by-event/4").json()
        assert view["order"]["event_status"] == "已消散"
        assert view["order"]["accepted"] is False
        assert view["order"]["available_action"] == "none"
        assert "尚未受理" in view["order"]["guidance"]
        # 现场尝试接手被拒。
        result = _accept(order["dispatch_no"], "陈现场", "南海")
        assert result["ok"] is False

    def test_accepted_order_survives_dissipation_and_keeps_investigation(self):
        # 先受理，之后另一班确认消散：现场已接手，应继续调查。
        order = _submit(3)["entry"]
        accepted = _accept(order["dispatch_no"], "李现场", "东海")
        pollution_id = accepted["pollution"]["id"]
        client.post("/api/red_tide_alert/3/actions", json={"action": "确认消散"})
        view = client.get("/api/red-tide/dispatch/by-event/3").json()
        assert view["order"]["accepted"] is True
        assert view["order"]["event_status"] == "已消散"
        assert view["order"]["available_action"] == "continue_investigation"
        assert "继续完成调查" in view["order"]["guidance"]
        # 排查记录仍保留实际接手人，可继续走提交流程。
        row = client.get(f"/api/pollution_source/{pollution_id}").json()
        assert row["accepted_by"] == "李现场"
        submit = client.post(
            f"/api/pollution_source/{pollution_id}/actions", json={"action": "提交结果"}
        )
        assert submit.json()["ok"] is True
        row2 = client.get(f"/api/pollution_source/{pollution_id}").json()
        assert row2["status"] == "已提交"
        # 回执字段未被通用动作清掉。
        assert row2["dispatch_no"] == order["dispatch_no"]
        assert row2["accepted_by"] == "李现场"
        assert row2["receipt_no"] is not None


class TestReceiptRetention:
    def test_close_abnormal_batch_keeps_receipt(self):
        order = _submit(2)["entry"]
        accepted = _accept(order["dispatch_no"], "刘污染", "黄海")
        pollution_id = accepted["pollution"]["id"]
        close = client.post(
            f"/api/pollution-source/dispatch-batch/{pollution_id}/close",
            json={"note": "异常批次核查关闭"},
        )
        assert close.json()["ok"] is True
        row = client.get(f"/api/pollution_source/{pollution_id}").json()
        assert row["status"] == "已确认"
        assert row["closed"] is True
        # 回执三要素与实际接手人全部留存。
        assert row["dispatch_no"] == order["dispatch_no"]
        assert row["receipt_no"] == accepted["order"]["receipt_no"]
        assert row["accepted_by"] == "刘污染"
        assert row["red_tide_id"] == 2
        # 派查单视图仍能查到现场已受理的回执。
        view = client.get("/api/red-tide/dispatch/by-event/2").json()
        assert view["order"]["accepted"] is True
        assert view["order"]["receipt_no"] == row["receipt_no"]

    def test_close_rejects_non_dispatch_record(self):
        # 种子排查记录 #1 不是派查受理记录，不能按派查批次关闭。
        resp = client.post("/api/pollution-source/dispatch-batch/1/close", json={})
        body = resp.json()
        assert body["ok"] is False
        assert "不是赤潮派查受理记录" in body["message"]

    def test_close_unknown_record_rejected(self):
        resp = client.post("/api/pollution-source/dispatch-batch/999/close", json={})
        assert resp.json()["ok"] is False


class TestDispatchQuery:
    def test_event_without_dispatch_reports_not_dispatched(self):
        body = client.get("/api/red-tide/dispatch/by-event/5").json()
        assert body["dispatched"] is False
        assert body["order"] is None

    def test_list_filter_by_status(self):
        order = _submit(4)["entry"]
        pending = client.get("/api/red-tide/dispatch?status=待受理").json()
        assert any(item["dispatch_no"] == order["dispatch_no"] for item in pending["items"])
        _accept(order["dispatch_no"], "陈现场", "南海")
        accepted = client.get("/api/red-tide/dispatch?status=已受理").json()
        assert any(item["dispatch_no"] == order["dispatch_no"] for item in accepted["items"])

    def test_get_order_by_id(self):
        order = _submit(2)["entry"]
        body = client.get(f"/api/red-tide/dispatch/{order['id']}").json()
        assert body["ok"] is True
        assert body["order"]["dispatch_no"] == order["dispatch_no"]
        missing = client.get("/api/red-tide/dispatch/999").json()
        assert missing["ok"] is False

    def test_dispatch_does_not_change_module_count(self):
        # 派查流程表与 18 个业务模块隔离。
        health = client.get("/api/health").json()
        assert health["modules"] == 18
        overview = client.get("/api/overview").json()
        assert len(overview["modules"]) == 18
