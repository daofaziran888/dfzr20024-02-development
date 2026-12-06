"""归还工作台领域服务。

把「归还验收」和「完成上架」拆成两个独立事实：

1. 馆员在归还台签收实际归还册数与保存情况（return_receipt 回执），
   同时生成一张上架交接单（shelf_handover）列出原架位，交库房办理；
2. 库房人员按交接单看到实物去向，签收实际架号/层号后才完成上架，
   调阅工作台据此恢复可借册数。

关键不变量：
- 同一调阅单累计已归册数不能超过实际借出册数；
- 分次归还的回执各自保留实归册数与签收时间，回执不可回退；
- 签收支持幂等令牌，响应中断后重试不会重复产生回执与上架待办；
- 已验收的书不再显示未归还，未上架的实物不计入下次调阅可借册数；
- 临时交接位只能登记暂存，不能直接登记为上架；
- 同一架位的未结上架单只有最早领取的一方能签收上架，后来者先改配。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

RECEIPT_MODULE = "return_receipt"
HANDOVER_MODULE = "shelf_handover"
LEND_MODULE = "lend"

# 交接单尚未完成上架的状态（待库房领取/已领取/已暂存都是未结待办）
HANDOVER_OPEN_STATUSES = ("待库房领取", "已领取", "已暂存")
# 库房已实际接收实物、可以签收上架的状态
HANDOVER_HELD_STATUSES = ("已领取", "已暂存")
RECEIVE_FALLBACK_WINDOW_MINUTES = 10


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _position_key(location: dict[str, Any] | None) -> tuple[str, str, str]:
    if not location:
        return ("", "", "")
    return (
        str(location.get("库房编号", "")).strip(),
        str(location.get("架号", "")).strip(),
        str(location.get("层号", "")).strip(),
    )


def _parse_int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError, AttributeError):
        return None


class ReturnWorkbenchService:
    """归还台与库房上架共用的领域服务。"""

    # ------------------------------------------------------------------ 读取
    def workbench(self) -> dict[str, Any]:
        """归还工作台总览：调阅单的实归册数与待上架册分开展示。"""
        lends = store.rows(LEND_MODULE)
        receipts = store.rows(RECEIPT_MODULE)
        handovers = store.rows(HANDOVER_MODULE)
        items = []
        for lend in lends:
            lend_receipts = [r for r in receipts if r.get("来源调阅单id") == lend["id"]]
            lend_handovers = [h for h in handovers if h.get("来源调阅单id") == lend["id"]]
            items.append({
                "调阅单id": lend["id"],
                "古籍编号": lend.get("古籍编号"),
                "调阅人": lend.get("调阅人"),
                "借出日期": lend.get("借出日期"),
                "借出册数": int(lend.get("借出册数", 0) or 0),
                "已归册数": int(lend.get("已归册数", 0) or 0),
                "待上架册数": int(lend.get("待上架册数", 0) or 0),
                "在外未归册数": max(
                    int(lend.get("借出册数", 0) or 0) - int(lend.get("已归册数", 0) or 0), 0),
                "归还状态": lend.get("归还状态", "在借中"),
                "原库房位置": lend.get("原库房位置"),
                "回执": [self._receipt_brief(r) for r in lend_receipts],
                "交接单": [self._handover_brief(h) for h in lend_handovers],
            })
        items.sort(key=lambda x: x["调阅单id"], reverse=True)
        return {
            "items": items,
            "open_handover_count": sum(1 for h in handovers if h.get("状态") in HANDOVER_OPEN_STATUSES),
            "receipt_count": len(receipts),
        }

    def list_receipts(self, lend_id: int | None = None) -> list[dict[str, Any]]:
        rows = store.rows(RECEIPT_MODULE)
        if lend_id is not None:
            rows = [r for r in rows if r.get("来源调阅单id") == lend_id]
        return sorted(rows, key=lambda r: r.get("签收时间", ""), reverse=True)

    def list_handovers(self, status: str | None = None) -> list[dict[str, Any]]:
        rows = store.rows(HANDOVER_MODULE)
        if status:
            rows = [h for h in rows if h.get("状态") == status]
        return sorted(rows, key=lambda h: h["id"], reverse=True)

    def availability(self) -> list[dict[str, Any]]:
        """每册古籍的可借册数：未上架实物不进入可借。"""
        books = store.rows("book")
        lends = store.rows(LEND_MODULE)
        result = []
        for book in books:
            code = str(book.get("馆藏编号", "")).strip()
            total = _parse_int(book.get("册数")) or 0
            active_lent = 0
            pending_shelf = 0
            for lend in lends:
                if str(lend.get("古籍编号", "")).strip() != code:
                    continue
                borrowed = int(lend.get("借出册数", 0) or 0)
                returned = int(lend.get("已归册数", 0) or 0)
                active_lent += max(borrowed - returned, 0)
                pending_shelf += int(lend.get("待上架册数", 0) or 0)
            available = max(total - active_lent - pending_shelf, 0)
            result.append({
                "馆藏编号": code,
                "书名": book.get("书名"),
                "总册数": total,
                "在借册数": active_lent,
                "待上架册数": pending_shelf,
                "可借册数": available,
            })
        return result

    # ------------------------------------------------------------- 馆员归还签收
    def receive_return(
        self,
        lend_id: int,
        returned_count: int,
        condition: str,
        librarian: str,
        client_token: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """馆员签收一次归还：写回执 + 生成上架交接单 + 回写调阅单。

        用 client_token 做幂等；没有令牌时，短时间内同内容重复签收也视为
        同一次请求的重试，避免响应中断导致册数和待办翻倍。
        """
        lend = store.find(LEND_MODULE, lend_id)
        if lend is None:
            return None, f"调阅单 {lend_id} 不存在或已归档"
        count = _parse_int(returned_count)
        if count is None or count <= 0:
            return None, "实归册数必须是大于 0 的整数"
        condition_text = str(condition or "").strip()
        if not condition_text:
            return None, "请填写归还时的保存情况"

        # 幂等：同一令牌只允许签收一次
        if client_token:
            existing = next(
                (r for r in store.rows(RECEIPT_MODULE)
                 if r.get("来源调阅单id") == lend_id and r.get("client_token") == client_token),
                None,
            )
            if existing is not None:
                return (
                    self._receive_response(existing, "归还已签收，请勿重复签收（幂等回执）"),
                    "归还已签收，请勿重复签收（幂等回执）",
                )

        borrowed = int(lend.get("借出册数", 0) or 0)
        already = int(lend.get("已归册数", 0) or 0)
        if already + count > borrowed:
            return None, (
                f"本次签收 {count} 册后累计已归 {already + count} 册，"
                f"超过调阅单实际借出 {borrowed} 册，不能签收"
            )

        # 无令牌兜底：中断重试识别（同调阅单、同册数、同保存情况、时间窗内）
        duplicate = self._find_recent_duplicate(lend_id, count, condition_text)
        if duplicate is not None:
            msg = "检测到重复签收请求，已按原回执处理，册数未重复增加"
            return self._receive_response(duplicate, msg), msg

        receipt_id = self._next_id(RECEIPT_MODULE)
        handover_id = self._next_id(HANDOVER_MODULE)
        signed_at = _now()
        origin = lend.get("原库房位置") or None

        # 1) 写归还回执（不可回退的事实）
        receipt = {
            "id": receipt_id,
            "status": "已确认",
            "pending": False,
            "abnormal": False,
            "来源调阅单id": lend_id,
            "古籍编号": lend.get("古籍编号"),
            "实归册数": count,
            "保存情况": condition_text,
            "签收人": str(librarian or "").strip() or "归还台馆员",
            "签收时间": signed_at,
            "client_token": client_token or "",
            "关联交接单id": handover_id,
        }
        with store.edit(RECEIPT_MODULE):
            store.rows(RECEIPT_MODULE).append(receipt)

        # 2) 生成上架交接单：列出原架位供库房办理，实物此时尚未上架
        handover = {
            "id": handover_id,
            "status": "待库房领取",
            "pending": True,
            "abnormal": False,
            "来源调阅单id": lend_id,
            "来源回执id": receipt_id,
            "古籍编号": lend.get("古籍编号"),
            "册数": count,
            "目标库房位置": origin,
            "状态": "待库房领取",
            "领取人": "",
            "领取时间": "",
            "实际上架位置": None,
            "上架签收人": "",
            "上架签收时间": "",
            "暂存位置": None,
            "完成时间": "",
        }
        with store.edit(HANDOVER_MODULE):
            store.rows(HANDOVER_MODULE).append(handover)

        # 3) 回写调阅单：实归册数与待上架册分账
        self._refresh_lend(lend_id)
        message = f"归还签收成功，已生成上架交接单 H-{handover_id:04d}"
        return self._receive_response(receipt, message), message

    # ------------------------------------------------------------- 库房领取/签收
    def claim_handover(self, handover_id: int, keeper: str) -> tuple[dict[str, Any] | None, str]:
        """库房人员领取交接单：表示实物已由库房接收。"""
        handover = store.find(HANDOVER_MODULE, handover_id)
        if handover is None:
            return None, f"上架交接单 {handover_id} 不存在"
        if handover.get("状态") != "待库房领取":
            return None, f"交接单当前状态为「{handover.get('状态')}」，不能重复领取"
        with store.edit(HANDOVER_MODULE):
            # 必须在事务内重新取行：块外 find 得到的是另一连接的快照对象，改它不会落库
            row = store.find(HANDOVER_MODULE, handover_id)
            row["状态"] = "已领取"
            row["status"] = "已领取"
            row["领取人"] = str(keeper or "").strip() or "库房经办人"
            row["领取时间"] = _now()
        return store.find(HANDOVER_MODULE, handover_id), f"交接单 H-{handover_id:04d} 已领取，实物由库房接收"

    def shelve_handover(
        self, handover_id: int, keeper: str, location_id: int | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """库房签收实际架号/层号，完成上架并恢复可借册数。"""
        handover = store.find(HANDOVER_MODULE, handover_id)
        if handover is None:
            return None, f"上架交接单 {handover_id} 不存在"
        if handover.get("状态") not in HANDOVER_OPEN_STATUSES:
            return None, f"交接单已{handover.get('状态')}，不能重复签收上架"
        if handover.get("状态") not in HANDOVER_HELD_STATUSES:
            return None, "请先由库房经办人领取交接单，再签收实际架位"

        target = self._resolve_target(handover, location_id)
        if target is None:
            return None, "未找到对应的库房架位，无法签收上架"
        if target.get("临时交接位"):
            return None, (
                f"{target.get('库房编号')}-{target.get('架号')}-{target.get('层号')} "
                "是临时交接位，只能登记暂存，不能直接登记为上架，请改配正式架位"
            )

        # 架位冲突：同一架位只有一个实物可签收上架，最早领取或已上架的一方占先
        blocker = self._earlier_claim_blocker(handover, target)
        if blocker is not None:
            return None, (
                f"架位 {target.get('架号')}-{target.get('层号')} 已被交接单 "
                f"H-{blocker['id']:04d}（{blocker.get('领取人') or '待领取'}）占用办理，"
                "本方须先改配其他架位或接收临时暂存，不能登记上架"
            )

        with store.edit(HANDOVER_MODULE):
            row = store.find(HANDOVER_MODULE, handover_id)
            row["状态"] = "已上架"
            row["status"] = "已上架"
            row["pending"] = False
            row["实际上架位置"] = {
                "id": target["id"], "库房编号": target.get("库房编号"),
                "架号": target.get("架号"), "层号": target.get("层号"),
            }
            row["目标库房位置"] = row["实际上架位置"]
            row["上架签收人"] = str(keeper or "").strip() or "库房管理员"
            row["上架签收时间"] = _now()
            row["完成时间"] = row["上架签收时间"]
            lend_id = row["来源调阅单id"]
        self._refresh_lend(lend_id)
        return store.find(HANDOVER_MODULE, handover_id), (
            f"交接单 H-{handover_id:04d} 已签收上架至 "
            f"{target.get('库房编号')}-{target.get('架号')}-{target.get('层号')}"
        )

    def reassign_handover(
        self, handover_id: int, new_location_id: int, keeper: str,
    ) -> tuple[dict[str, Any] | None, str]:
        """改配架位：冲突时后来一方把交接单调到另一正式架位。"""
        handover = store.find(HANDOVER_MODULE, handover_id)
        if handover is None:
            return None, f"上架交接单 {handover_id} 不存在"
        if handover.get("状态") not in HANDOVER_OPEN_STATUSES:
            return None, f"交接单已{handover.get('状态')}，不能改配"
        target = next(
            (row for row in store.rows("storage") if row.get("id") == new_location_id), None)
        if target is None:
            return None, f"库房位置 {new_location_id} 不存在"
        if target.get("临时交接位"):
            return None, "临时交接位不能作为正式上架架位，请改配其他架位"

        with store.edit(HANDOVER_MODULE):
            row = store.find(HANDOVER_MODULE, handover_id)
            row["目标库房位置"] = {
                "id": target["id"], "库房编号": target.get("库房编号"),
                "架号": target.get("架号"), "层号": target.get("层号"),
            }
            if row.get("状态") == "待库房领取":
                row["状态"] = "已领取"
                row["status"] = "已领取"
                row["领取人"] = str(keeper or "").strip() or "库房经办人"
                row["领取时间"] = _now()
        conflict = self.conflict_check(handover_id)
        return store.find(HANDOVER_MODULE, handover_id), conflict["message"]

    def accept_temp_holding(
        self, handover_id: int, temp_location_id: int, keeper: str,
    ) -> tuple[dict[str, Any] | None, str]:
        """接收实物进入临时交接位：登记暂存，不等于上架。"""
        handover = store.find(HANDOVER_MODULE, handover_id)
        if handover is None:
            return None, f"上架交接单 {handover_id} 不存在"
        if handover.get("状态") not in HANDOVER_OPEN_STATUSES:
            return None, f"交接单已{handover.get('状态')}，不能登记暂存"
        location = next(
            (row for row in store.rows("storage") if row.get("id") == temp_location_id), None)
        if location is None:
            return None, f"库房位置 {temp_location_id} 不存在"
        if not location.get("临时交接位"):
            return None, "该位置是正式架位，接收暂存请选择临时交接位"
        with store.edit(HANDOVER_MODULE):
            row = store.find(HANDOVER_MODULE, handover_id)
            row["状态"] = "已暂存"
            row["status"] = "已暂存"
            row["暂存位置"] = {
                "id": location["id"], "库房编号": location.get("库房编号"),
                "架号": location.get("架号"), "层号": location.get("层号"),
            }
            row["领取人"] = str(keeper or "").strip() or row.get("领取人") or "库房经办人"
            if not row.get("领取时间"):
                row["领取时间"] = _now()
        # 暂存仍是未结待办：待上架册数不变
        return store.find(HANDOVER_MODULE, handover_id), (
            f"实物已登记暂存于 {location.get('库房编号')}-{location.get('架号')}-"
            f"{location.get('层号')}，尚未完成上架"
        )

    def conflict_check(self, handover_id: int) -> dict[str, Any]:
        """两位经办人从原单核对：能否继续办理所选架位，谁必须先改配/接收暂存。"""
        handover = store.find(HANDOVER_MODULE, handover_id)
        if handover is None:
            return {"ok": False, "message": f"上架交接单 {handover_id} 不存在", "blockers": []}
        if not handover.get("目标库房位置"):
            return {
                "ok": False,
                "message": "本单尚未指定目标架位，请先改配到一个正式架位后再办理签收上架",
                "can_continue": False,
                "blockers": [],
                "target": None,
            }
        target = handover.get("目标库房位置") or {}
        key = _position_key(target)
        blockers = []
        for other in store.rows(HANDOVER_MODULE):
            if other["id"] == handover_id:
                continue
            other_pos = other.get("实际上架位置") or other.get("目标库房位置")
            if _position_key(other_pos) != key:
                continue
            if other.get("状态") in HANDOVER_OPEN_STATUSES or other.get("状态") == "已上架":
                blockers.append({
                    "交接单id": other["id"],
                    "来源调阅单id": other.get("来源调阅单id"),
                    "古籍编号": other.get("古籍编号"),
                    "状态": other.get("状态"),
                    "领取人": other.get("领取人"),
                    "领取时间": other.get("领取时间"),
                })

        earlier = self._earlier_claim_blocker(handover, target)
        if earlier is not None:
            message = (
                f"架位 {target.get('架号')}-{target.get('层号')} 存在更早领取的交接单 "
                f"H-{earlier['id']:04d}，本单必须先改配其他架位或登记临时暂存，"
                "只有一个实物可签收该架位"
            )
            can_continue = False
        elif blockers:
            message = (
                f"架位 {target.get('架号')}-{target.get('层号')} 尚有 "
                f"{len(blockers)} 张交接单，本单已领取可优先签收，对方需改配"
            )
            can_continue = handover.get("状态") in HANDOVER_HELD_STATUSES
        else:
            message = f"架位 {target.get('架号')}-{target.get('层号')} 无冲突，可继续办理签收上架"
            can_continue = handover.get("状态") in HANDOVER_HELD_STATUSES
        return {
            "ok": can_continue,
            "message": message,
            "can_continue": can_continue,
            "blockers": blockers,
            "target": target,
        }

    # ------------------------------------------------------------------ 内部
    def _refresh_lend(self, lend_id: int) -> dict[str, Any]:
        """按回执与交接单重算调阅单的已归/待上架册数与归还状态。"""
        with store.edit(LEND_MODULE):
            lend = store.find(LEND_MODULE, lend_id)
            if lend is None:
                return {}
            receipts = store.rows(RECEIPT_MODULE)
            handovers = store.rows(HANDOVER_MODULE)
            returned = sum(
                int(r.get("实归册数", 0) or 0)
                for r in receipts if r.get("来源调阅单id") == lend_id
            )
            pending_shelf = sum(
                int(h.get("册数", 0) or 0)
                for h in handovers
                if h.get("来源调阅单id") == lend_id
                and h.get("状态") in HANDOVER_OPEN_STATUSES + ("已暂存",)
            )
            borrowed = int(lend.get("借出册数", 0) or 0)
            lend["已归册数"] = returned
            lend["待上架册数"] = pending_shelf
            if returned >= borrowed:
                state = "已验收"
            elif returned > 0:
                state = "部分归还"
            else:
                state = "在借中"
            lend["归还状态"] = state
            lend["状态"] = state
            lend["receipt_ids"] = [r["id"] for r in receipts if r.get("来源调阅单id") == lend_id]
            lend["handover_ids"] = [h["id"] for h in handovers if h.get("来源调阅单id") == lend_id]
            lend["pending"] = pending_shelf > 0
            return dict(lend)

    def _find_recent_duplicate(
        self, lend_id: int, count: int, condition_text: str,
    ) -> dict[str, Any] | None:
        cutoff = datetime.now().timestamp() - RECEIVE_FALLBACK_WINDOW_MINUTES * 60
        for receipt in store.rows(RECEIPT_MODULE):
            if receipt.get("来源调阅单id") != lend_id:
                continue
            if int(receipt.get("实归册数", 0) or 0) != count:
                continue
            if str(receipt.get("保存情况", "")).strip() != condition_text:
                continue
            try:
                signed_ts = datetime.strptime(
                    receipt.get("签收时间", ""), "%Y-%m-%d %H:%M:%S").timestamp()
            except ValueError:
                continue
            if signed_ts >= cutoff:
                return receipt
        return None

    def _earlier_claim_blocker(
        self, handover: dict[str, Any], target: dict[str, Any],
    ) -> dict[str, Any] | None:
        """返回在同一架位上挡住本单上架的交接单。

        - 已上架的实物持续占用架位，任何后来单都不能再登记到该架位；
        - 未结单中，更早领取（或同属未领取时原单号更小）的一方优先；
        - 本单未领取时，任何已领取的单都优先于本单。
        """
        key = _position_key(target)
        own_claim = self._claim_timestamp(handover)
        for other in store.rows(HANDOVER_MODULE):
            if other["id"] == handover["id"]:
                continue
            if _position_key(other.get("实际上架位置") or other.get("目标库房位置")) != key:
                continue
            if other.get("状态") == "已上架":
                return other
            if other.get("状态") not in HANDOVER_OPEN_STATUSES:
                continue
            other_claim = self._claim_timestamp(other)
            # 对方已领取：领取时间更早者优先；同一秒领取时原单号更小者优先；
            # 本单尚未领取时，任何已领取单都优先于本单。
            if other.get("状态") == "已领取" and (
                own_claim is None
                or other_claim < own_claim
                or (other_claim == own_claim and other["id"] < handover["id"])
            ):
                return other
            # 双方都未领取：id 更小的原单优先，本单不是更早者即被挡
            if other.get("状态") == "待库房领取" and own_claim is None and other["id"] < handover["id"]:
                return other
        return None

    @staticmethod
    def _claim_timestamp(handover: dict[str, Any]) -> float | None:
        raw = handover.get("领取时间") or ""
        try:
            return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            return None

    def _resolve_target(
        self, handover: dict[str, Any], location_id: int | None,
    ) -> dict[str, Any] | None:
        if location_id is not None:
            return next(
                (row for row in store.rows("storage") if row.get("id") == location_id), None)
        target = handover.get("目标库房位置") or {}
        target_id = target.get("id")
        if target_id is None:
            return None
        return next(
            (row for row in store.rows("storage") if row.get("id") == target_id), None)

    @staticmethod
    def _next_id(module: str) -> int:
        return max((int(row.get("id", 0)) for row in store.rows(module)), default=0) + 1

    @staticmethod
    def _receipt_brief(receipt: dict[str, Any]) -> dict[str, Any]:
        return {
            "回执id": receipt["id"],
            "实归册数": receipt.get("实归册数"),
            "保存情况": receipt.get("保存情况"),
            "签收人": receipt.get("签收人"),
            "签收时间": receipt.get("签收时间"),
        }

    @staticmethod
    def _handover_brief(handover: dict[str, Any]) -> dict[str, Any]:
        return {
            "交接单id": handover["id"],
            "册数": handover.get("册数"),
            "状态": handover.get("状态"),
            "目标位置": handover.get("目标库房位置"),
            "实际上架位置": handover.get("实际上架位置"),
            "暂存位置": handover.get("暂存位置"),
            "领取人": handover.get("领取人"),
            "上架签收时间": handover.get("上架签收时间"),
        }

    def _receive_response(self, receipt: dict[str, Any], message: str) -> dict[str, Any]:
        return {
            "message": message,
            "receipt": receipt,
            "handover": store.find(HANDOVER_MODULE, receipt.get("关联交接单id")),
            "lend": store.find(LEND_MODULE, receipt.get("来源调阅单id")),
        }


return_service = ReturnWorkbenchService()
