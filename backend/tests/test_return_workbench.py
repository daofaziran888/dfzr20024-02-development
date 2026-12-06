"""归还工作台测试：归还验收与上架交接两个事实、幂等签收、架位冲突裁决。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# 测试使用独立 SQLite 文件，避免与开发库互相污染。
os.environ.setdefault("WORKBENCH_DB", "runtime/test-return.sqlite3")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.seed import SEED_ROWS  # noqa: E402
from app.store import store  # noqa: E402

client = TestClient(app)


def _reset_store():
    """重置归还相关模块到种子状态。"""
    import json
    import sqlite3
    from contextlib import closing

    with closing(store.connect()) as db, db:
        for name, rows in SEED_ROWS.items():
            db.execute(
                "UPDATE modules SET records=? WHERE name=?",
                (json.dumps(rows, ensure_ascii=False), name),
            )
    return store


def _workbench_lend(lend_id):
    data = client.get("/api/return/workbench").json()
    return next(item for item in data["items"] if item["调阅单id"] == lend_id)


def _availability(book_code):
    return next(item for item in client.get("/api/return/availability").json()
                if item["馆藏编号"] == book_code)


def test_workbench_seed_splits_returned_and_pending():
    """种子数据：两册同借的调阅单初始在外 2 册、待上架 0 册，可借为 0。"""
    _reset_store()
    item = _workbench_lend(2)
    assert item["借出册数"] == 2
    assert item["已归册数"] == 0
    assert item["待上架册数"] == 0
    assert item["在外未归册数"] == 2
    assert item["归还状态"] == "在借中"
    # BK-0002 总 2 册全部在借，可借为 0
    avail = _availability("BK-0002")
    assert avail["可借册数"] == 0
    assert avail["在借册数"] == 2


def test_partial_return_full_lifecycle():
    """两册同借先归还一册：回执、交接单、册数分账与上架恢复全链路。"""
    _reset_store()
    # 馆员签收第一册（带幂等令牌）
    resp = client.post("/api/return/receive", json={
        "lend_id": 2, "returned_count": 1,
        "condition": "封面轻微磨损，内页完好",
        "librarian": "前台馆员周敏", "client_token": "token-lend2-return-1",
    })
    data = resp.json()
    assert data["ok"] is True
    receipt = data["data"]["receipt"]
    handover = data["data"]["handover"]
    assert receipt["实归册数"] == 1
    assert receipt["保存情况"] == "封面轻微磨损，内页完好"
    assert handover["状态"] == "待库房领取"
    # 交接单列出原 A/B 架位置供库房办理
    assert handover["目标库房位置"]["架号"] == "B-2"
    assert handover["实际上架位置"] is None

    # 工作台：实归 1 与待上架 1 分开展示
    item = _workbench_lend(2)
    assert item["已归册数"] == 1
    assert item["待上架册数"] == 1
    assert item["在外未归册数"] == 1
    assert item["归还状态"] == "部分归还"
    # 已验收的书不再显示未归还，但未上架实物不进入可借
    avail = _availability("BK-0002")
    assert avail["可借册数"] == 0
    assert avail["待上架册数"] == 1
    assert avail["在借册数"] == 1


def test_return_cannot_exceed_borrowed():
    """同一调阅单累计已归册数不能超过实际借出册数。"""
    _reset_store()
    ok = client.post("/api/return/receive", json={
        "lend_id": 2, "returned_count": 1,
        "condition": "完好", "client_token": "t-exceed-1",
    }).json()
    assert ok["ok"] is True
    # 再签 2 册将累计到 3，超过借出 2 册
    bad = client.post("/api/return/receive", json={
        "lend_id": 2, "returned_count": 2,
        "condition": "完好", "client_token": "t-exceed-2",
    }).json()
    assert bad["ok"] is False
    assert "超过" in bad["message"]
    item = _workbench_lend(2)
    assert item["已归册数"] == 1
    assert len(item["回执"]) == 1


def test_receive_is_idempotent_with_same_token():
    """响应中断后用同一令牌再次签收，册数和上架待办不能增加一遍。"""
    _reset_store()
    payload = {
        "lend_id": 2, "returned_count": 1,
        "condition": "完好", "client_token": "token-idem-1",
    }
    first = client.post("/api/return/receive", json=payload).json()
    second = client.post("/api/return/receive", json=payload).json()
    assert first["ok"] is True and second["ok"] is True
    assert first["data"]["receipt"]["id"] == second["data"]["receipt"]["id"]
    item = _workbench_lend(2)
    assert item["已归册数"] == 1
    assert item["待上架册数"] == 1
    assert len(item["回执"]) == 1
    assert len(item["交接单"]) == 1


def test_receive_duplicate_fallback_without_token():
    """无令牌时短时间内同内容重复提交也识别为重试，不翻倍。"""
    _reset_store()
    body = {"lend_id": 2, "returned_count": 1, "condition": "书脊开裂"}
    first = client.post("/api/return/receive", json=body).json()
    second = client.post("/api/return/receive", json=body).json()
    assert first["ok"] is True and second["ok"] is True
    assert first["data"]["receipt"]["id"] == second["data"]["receipt"]["id"]
    assert len(_workbench_lend(2)["回执"]) == 1


def test_split_returns_keep_separate_receipts():
    """分次归还的回执保留各自实归册数和签收时间。"""
    _reset_store()
    client.post("/api/return/receive", json={
        "lend_id": 2, "returned_count": 1, "condition": "完好",
        "client_token": "split-1",
    })
    client.post("/api/return/receive", json={
        "lend_id": 2, "returned_count": 1, "condition": "第二册水渍",
        "client_token": "split-2",
    })
    receipts = client.get("/api/return/receipts", params={"lend_id": 2}).json()
    assert len(receipts) == 2
    counts = sorted(r["实归册数"] for r in receipts)
    assert counts == [1, 1]
    assert all(r["签收时间"] for r in receipts)
    item = _workbench_lend(2)
    assert item["已归册数"] == 2
    assert item["待上架册数"] == 2
    assert item["归还状态"] == "已验收"
    # 两册都验收但都未上架：没有一册显示未归还，可借仍为 0
    assert item["在外未归册数"] == 0
    assert _availability("BK-0002")["可借册数"] == 0


def test_same_shelf_two_claimed_handovers_conflict():
    """两张已领取上架单选中同一架位：先领取者上架，后来者被挡须改配。"""
    _reset_store()
    # 调阅单 2（BK-0002，共 2 册）归还第一册，原架位 storage id=4（B-2-1）
    r1 = client.post("/api/return/receive", json={
        "lend_id": 2, "returned_count": 1, "condition": "完好", "client_token": "c-1",
    }).json()
    h1 = r1["data"]["handover"]["id"]

    # 另一套书：BK-0002 再建一张调阅单（第二册），原架位 storage id=6，归还后改配到 B-2-1 制造冲突
    lend_resp = client.post("/api/lend", json={"values": {
        "古籍编号": "BK-0002", "调阅人": "陈学者", "调阅目的": "版本比对",
        "借出日期": "2026-09-01", "预计归还": "2026-11-01",
        "借出册数": "1", "库房位置id": "6",
    }}).json()
    assert lend_resp["ok"] is True, lend_resp["message"]
    new_lend_id = lend_resp["entry"]["id"]
    r2 = client.post("/api/return/receive", json={
        "lend_id": new_lend_id, "returned_count": 1,
        "condition": "完好", "client_token": "c-2",
    }).json()
    h2 = r2["data"]["handover"]["id"]

    # 两位库房经办人各自领取
    assert client.post(f"/api/return/handovers/{h1}/claim",
                       json={"keeper": "库房甲"}).json()["ok"] is True
    assert client.post(f"/api/return/handovers/{h2}/claim",
                       json={"keeper": "库房乙"}).json()["ok"] is True
    # 第二张改配到与第一张相同的架位 storage id=4（B-2-1）
    client.post(f"/api/return/handovers/{h2}/reassign",
                json={"new_location_id": 4, "keeper": "库房乙"})

    # 冲突核对：本单不能继续，必须先改配
    conflict = client.get(f"/api/return/handovers/{h2}/conflicts").json()
    assert conflict["can_continue"] is False
    assert any(b["交接单id"] == h1 for b in conflict["blockers"])

    # 后来者直接签收上架被拒
    blocked = client.post(f"/api/return/handovers/{h2}/shelve",
                          json={"keeper": "库房乙"}).json()
    assert blocked["ok"] is False
    assert "改配" in blocked["message"] or "占用" in blocked["message"]

    # 先领取的一方正常签收上架，第一册恢复可借；但第二册（h2）仍待上架，不计入可借
    ok = client.post(f"/api/return/handovers/{h1}/shelve",
                     json={"keeper": "库房甲"}).json()
    assert ok["ok"] is True
    assert ok["entry"]["实际上架位置"]["架号"] == "B-2"
    item = _workbench_lend(2)
    assert item["待上架册数"] == 0
    avail = _availability("BK-0002")
    assert avail["待上架册数"] == 1
    assert avail["在借册数"] == 1
    assert avail["可借册数"] == 0

    # 架位已被实物占用，后来者即便再试仍被挡，改配到其他架位后才能上架
    still_blocked = client.post(f"/api/return/handovers/{h2}/shelve",
                                json={"keeper": "库房乙"}).json()
    assert still_blocked["ok"] is False
    moved = client.post(f"/api/return/handovers/{h2}/reassign",
                        json={"new_location_id": 6, "keeper": "库房乙"}).json()
    assert moved["ok"] is True
    shelved = client.post(f"/api/return/handovers/{h2}/shelve",
                          json={"keeper": "库房乙"}).json()
    assert shelved["ok"] is True
    # 已归还的两册全部上架恢复可借；调阅单 2 尚有 1 册未归还，仍在借
    final = _availability("BK-0002")
    assert final["待上架册数"] == 0
    assert final["在借册数"] == 1
    assert final["可借册数"] == 1


def test_temp_holding_is_not_shelving():
    """临时交接位只能登记暂存：不能当架位上架，暂存后仍占待上架册数。"""
    _reset_store()
    r = client.post("/api/return/receive", json={
        "lend_id": 1, "returned_count": 1, "condition": "完好", "client_token": "hold-1",
    }).json()
    handover_id = r["data"]["handover"]["id"]
    client.post(f"/api/return/handovers/{handover_id}/claim", json={"keeper": "库房丙"})

    # 直接把临时交接位（storage id=5）当实际上架位置登记，应被拒绝
    bad = client.post(f"/api/return/handovers/{handover_id}/shelve",
                      json={"keeper": "库房丙", "location_id": 5}).json()
    assert bad["ok"] is False
    assert "临时交接位" in bad["message"]

    # 正确做法：先接收临时暂存
    held = client.post(f"/api/return/handovers/{handover_id}/temp-holding",
                       json={"temp_location_id": 5, "keeper": "库房丙"}).json()
    assert held["ok"] is True
    assert held["entry"]["状态"] == "已暂存"
    assert held["entry"]["实际上架位置"] is None
    item = _workbench_lend(1)
    assert item["待上架册数"] == 1
    assert _availability("BK-0001")["可借册数"] == 0

    # 暂存后改配正式架位再签收上架
    client.post(f"/api/return/handovers/{handover_id}/reassign",
                json={"new_location_id": 3, "keeper": "库房丙"})
    done = client.post(f"/api/return/handovers/{handover_id}/shelve",
                       json={"keeper": "库房丙"}).json()
    assert done["ok"] is True
    assert _availability("BK-0001")["可借册数"] == 1


def test_receipts_never_rollback():
    """归还回执不回退：交接单全部上架后，回执与累计已归册数仍保留。"""
    _reset_store()
    client.post("/api/return/receive", json={
        "lend_id": 1, "returned_count": 1, "condition": "完好", "client_token": "rb-1",
    })
    handover_id = client.get("/api/return/handovers").json()[0]["id"]
    client.post(f"/api/return/handovers/{handover_id}/claim", json={"keeper": "库房丁"})
    client.post(f"/api/return/handovers/{handover_id}/shelve", json={"keeper": "库房丁"})

    item = _workbench_lend(1)
    assert item["已归册数"] == 1
    assert item["待上架册数"] == 0
    assert item["归还状态"] == "已验收"
    receipts = client.get("/api/return/receipts", params={"lend_id": 1}).json()
    assert len(receipts) == 1
    assert receipts[0]["实归册数"] == 1


def test_shelve_requires_claim_first():
    """未领取的交接单不能直接签收实际架位。"""
    _reset_store()
    r = client.post("/api/return/receive", json={
        "lend_id": 1, "returned_count": 1, "condition": "完好", "client_token": "pre-1",
    }).json()
    handover_id = r["data"]["handover"]["id"]
    bad = client.post(f"/api/return/handovers/{handover_id}/shelve",
                      json={"keeper": "库房戊"}).json()
    assert bad["ok"] is False
    assert "领取" in bad["message"]


def test_lend_storage_location_validation():
    """调阅单原库房位置：不提供可留空，提供但不存在/为临时交接位则拒绝。"""
    _reset_store()
    # 提供了但查无此架位：拒绝
    missing = client.post("/api/lend", json={"values": {
        "古籍编号": "BK-0001", "调阅人": "测试人", "调阅目的": "测试",
        "库房编号": "NOPE", "架号": "X", "层号": "9",
    }}).json()
    assert missing["ok"] is False
    assert "架位" in missing["message"]
    # 临时交接位：拒绝
    temp = client.post("/api/lend", json={"values": {
        "古籍编号": "BK-0001", "调阅人": "测试人", "调阅目的": "测试",
        "库房位置id": "5",
    }}).json()
    assert temp["ok"] is False
    assert "临时交接位" in temp["message"]
    # 完全不提供位置：允许，原库房位置留空
    none_loc = client.post("/api/lend", json={"values": {
        "古籍编号": "BK-0001", "调阅人": "测试人", "调阅目的": "测试",
        "借出日期": "2026-09-01", "预计归还": "2026-11-01", "借出册数": "1",
    }}).json()
    assert none_loc["ok"] is True
    assert none_loc["entry"]["原库房位置"] is None


def test_handover_without_origin_needs_reassign_before_shelve():
    """无原架位的调阅归还：交接单不带目标架位，须先改配才能签收上架。"""
    _reset_store()
    # BK-0003 共 1 册且无在借调阅单，便于核对最终可借恢复为 1
    lend_resp = client.post("/api/lend", json={"values": {
        "古籍编号": "BK-0003", "调阅人": "测试人", "调阅目的": "测试",
        "借出日期": "2026-09-01", "预计归还": "2026-11-01", "借出册数": "1",
    }}).json()
    lend_id = lend_resp["entry"]["id"]
    r = client.post("/api/return/receive", json={
        "lend_id": lend_id, "returned_count": 1,
        "condition": "完好", "client_token": "no-loc-1",
    }).json()
    handover_id = r["data"]["handover"]["id"]
    assert r["data"]["handover"]["目标库房位置"] is None
    client.post(f"/api/return/handovers/{handover_id}/claim", json={"keeper": "库房己"})
    # 未改配前直接上架：拒绝
    no_target = client.post(f"/api/return/handovers/{handover_id}/shelve",
                            json={"keeper": "库房己"}).json()
    assert no_target["ok"] is False
    # 冲突核对提示先改配
    conflict = client.get(f"/api/return/handovers/{handover_id}/conflicts").json()
    assert conflict["can_continue"] is False
    # 改配到正式架位后正常上架，恢复可借
    client.post(f"/api/return/handovers/{handover_id}/reassign",
                json={"new_location_id": 3, "keeper": "库房己"})
    done = client.post(f"/api/return/handovers/{handover_id}/shelve",
                       json={"keeper": "库房己"}).json()
    assert done["ok"] is True
    assert _availability("BK-0003")["可借册数"] == 1
