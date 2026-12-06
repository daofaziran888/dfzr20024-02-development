"""调阅记录领域服务：job-timeline视图，关联古籍、库房管理与归还工作台。"""
from __future__ import annotations
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class LendService(BaseModuleService):
    MODULE = "lend"
    ENTITY = "调阅单"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "古籍编号", "调阅人", "调阅目的", "借出日期", "预计归还", "审批人", "状态",
        "借出册数", "已归册数", "待上架册数", "归还状态",
    ]
    REQUIRED_FIELDS = ["古籍编号", "调阅人", "调阅目的"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "提交调阅单": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        # 验证预计归还不早于借出日期
        lend_date = str(values.get("借出日期", "")).strip()
        return_date = str(values.get("预计归还", "")).strip()
        if lend_date and return_date:
            try:
                ld = datetime.strptime(lend_date, "%Y-%m-%d")
                rd = datetime.strptime(return_date, "%Y-%m-%d")
                if rd < ld:
                    return None, [f"预计归还 {return_date} 早于借出日期 {lend_date}"]
            except ValueError:
                pass

        book_code = str(values.get("古籍编号", "")).strip()
        book = next(
            (row for row in store.rows("book") if str(row.get("馆藏编号", "")).strip() == book_code),
            None,
        )
        if book is None:
            return None, [f"未找到馆藏编号为 {book_code} 的古籍，无法提交调阅"]

        # 借出册数：缺省按 1 册，且必须是正整数，不能超过该古籍总册数
        raw_count = str(values.get("借出册数", "1")).strip() or "1"
        try:
            borrowed_count = int(raw_count)
        except ValueError:
            return None, [f"借出册数必须是整数，收到：{raw_count}"]
        if borrowed_count <= 0:
            return None, ["借出册数必须大于 0"]
        try:
            total_count = int(str(book.get("册数", "1")).strip() or "1")
        except ValueError:
            total_count = 1
        if borrowed_count > total_count:
            return None, [
                f"借出册数 {borrowed_count} 超过《{book.get('书名', book_code)}》总册数 {total_count}"
            ]

        # 原库房位置：提供时必须存在且不能是临时交接位；不提供则留空，
        # 上架交接单先不带目标架位，由库房在改配环节落实正式架位。
        location = None
        if self._location_provided(values):
            location = self._resolve_location(values)
            if location is None:
                return None, [
                    "未找到对应的库房架位，请核对原库房位置（库房编号/架号/层号），或留空由库房改配"
                ]
            if location.get("临时交接位"):
                return None, ["临时交接位不能作为调阅出库的原库房位置"]

        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS if field not in (
            "借出册数", "已归册数", "待上架册数", "归还状态")})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        entry["借出册数"] = borrowed_count
        entry["已归册数"] = 0
        entry["待上架册数"] = 0
        entry["归还状态"] = "在借中"
        entry["原库房位置"] = (
            {
                "id": location["id"], "库房编号": location.get("库房编号"),
                "架号": location.get("架号"), "层号": location.get("层号"),
            }
            if location else None
        )
        entry["receipt_ids"] = []
        entry["handover_ids"] = []
        rows.append(entry)
        return entry, []

    @staticmethod
    def _location_provided(values: dict[str, Any]) -> bool:
        return any(
            str(values.get(field) or "").strip()
            for field in ("库房位置id", "storage_id", "库房编号", "架号", "层号")
        )

    @staticmethod
    def _resolve_location(values: dict[str, Any]) -> dict[str, Any] | None:
        storage_rows = store.rows("storage")
        raw_id = values.get("库房位置id") or values.get("storage_id")
        if raw_id not in (None, ""):
            try:
                loc_id = int(raw_id)
            except (TypeError, ValueError):
                return None
            return next((row for row in storage_rows if row.get("id") == loc_id), None)
        room = str(values.get("库房编号", "")).strip()
        shelf = str(values.get("架号", "")).strip()
        layer = str(values.get("层号", "")).strip()
        if not any((room, shelf, layer)):
            return None
        return next(
            (row for row in storage_rows
             if str(row.get("库房编号", "")).strip() == room
             and str(row.get("架号", "")).strip() == shelf
             and str(row.get("层号", "")).strip() == layer),
            None,
        )

    def lend_timeline(self) -> list[dict[str, Any]]:
        """返回调阅时间线。"""
        rows = store.rows(self.MODULE)
        timeline = []
        for r in rows:
            timeline.append({
                "id": r["id"],
                "古籍编号": r.get("古籍编号"),
                "调阅人": r.get("调阅人"),
                "借出日期": r.get("借出日期"),
                "预计归还": r.get("预计归还"),
                "状态": r.get("状态"),
                "调阅目的": r.get("调阅目的"),
            })
        timeline.sort(key=lambda x: str(x.get("借出日期", "")) or "9999", reverse=True)
        return timeline

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        # 关联库房管理：统计调阅涉及的书籍
        book_ids = set(str(r.get("古籍编号", "")) for r in rows)
        storage_rows = store.rows("storage")
        return {
            "module": self.MODULE, "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录", "count": len(rows),
            "by_status": by_status, "abnormal": sum(1 for r in rows if r.get("abnormal")),
            "unique_books_lent": len(book_ids),
            "storage_locations": len(storage_rows),
            "timeline": self.lend_timeline()[:10],
        }
