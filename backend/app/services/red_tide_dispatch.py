"""赤潮派单领域服务。

赤潮上报后按巡查范围把派单拆给两个监测班（甲班/乙班），每个区段只有一个有效工单。
本服务解决三件事：

1. 断线重发的幂等恢复：同一警情重发不会重复建工单，而是补发「赤潮派单回执」，
   回执带每段当前进度，值班员据此判断哪一段该补派。
2. 分段办理与隔离：各班只能领自己巡查范围内的工单，甲班领单不能替乙班办掉另一段；
   水质监测班凭回执里的实际样本号，从此前进度继续采样。
3. 分段核销与整轮核销：一个区段凭有效实测即可先核销；整轮集中核销要求两班都已接手；
   赤潮确认消散时逐段核对领取与实测结果，已上报不等于两段都查完。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

MODULE = "red_tide_dispatch"
WATER_QUALITY_MODULE = "water_quality"
RED_TIDE_MODULE = "red_tide_alert"

# 工单状态机：已创建 → 已领取 → 已采样 → 已核销
ORDER_CREATED = "已创建"
ORDER_CLAIMED = "已领取"
ORDER_SAMPLED = "已采样"
ORDER_WRITTEN_OFF = "已核销"

# 轮次状态
ROUND_PENDING = "派单中"       # 回包中断、尚无正式回执
ROUND_RECEIPT_ISSUED = "已回执"
ROUND_PART_WRITTEN_OFF = "部分核销"
ROUND_WRITTEN_OFF = "整轮核销"

# 两个固定巡查区段，对应两个值班监测班
SEGMENTS = [
    {"team": "甲班", "patrol_scope": "北区段", "sample_no": "quality_q80"},
    {"team": "乙班", "patrol_scope": "南区段", "sample_no": "quality_q90"},
]


class RedTideDispatchError(Exception):
    """业务校验失败：消息直接回给值班员。"""


class RedTideDispatchService:
    """赤潮派单、断线恢复、领单采样与核销的全部状态流转都收敛在这里。"""

    # ── 查询 ────────────────────────────────────────────────

    def list_rounds(self) -> list[dict[str, Any]]:
        return list(store.rows(MODULE))

    def get_round(self, round_id: int) -> dict[str, Any] | None:
        return store.find(MODULE, round_id)

    def find_by_alert(self, alert_id: int) -> dict[str, Any] | None:
        return next(
            (r for r in store.rows(MODULE) if r.get("alert_id") == alert_id),
            None,
        )

    def receipt(self, round_id: int) -> dict[str, Any]:
        """赤潮派单回执：逐段列出实际样本、领取/采样/核销进度和待办。"""
        round_entry = self._require_round(round_id)
        return self._build_receipt(round_entry)

    # ── 派单与断线恢复 ───────────────────────────────────────

    def dispatch(self, alert_id: int, *, operator: str = "值班员") -> tuple[dict[str, Any], bool]:
        """上报赤潮并派单到两个班。

        返回 ``(派单轮次, 是否新建)``。同一警情重复上报时不重复建工单，
        直接回到既有轮次，保证每段始终只有一个有效工单。
        """
        with store.edit(MODULE):
            self._require_alert(alert_id)
            existing = self.find_by_alert(alert_id)
            if existing is not None:
                self._log(existing, "重复上报", f"{operator}对警情R-T{alert_id}重复上报，沿用原派单轮次，不重复建工单")
                return existing, False

            rows = store.rows(MODULE)
            round_entry: dict[str, Any] = {
                "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                "alert_id": alert_id,
                "dispatch_no": f"R-T{alert_id}",
                "status": ROUND_PENDING,
                "receipt_issued": False,
                "retransmit_count": 0,
                "created_at": self._now(),
                "events": [],
                "segments": [self._new_segment(alert_id, spec) for spec in SEGMENTS],
            }
            self._log(round_entry, "赤潮上报", f"{operator}上报警情R-T{alert_id}，按巡查范围派单到甲班、乙班")
            rows.append(round_entry)
            return round_entry, True

    def retransmit(self, alert_id: int, *, operator: str = "值班员") -> dict[str, Any]:
        """断线后恢复原上报：补发派单回执，返回当前进度与仍需补派的区段。

        重发不新建任何工单；第一次重发时把轮次从「派单中（回包中断）」推进到
        「已回执」，之后再重发只累加次数并原样回最新进度。
        """
        # 原上报在服务端也没落地时，先按正常派单补建（独立事务），仍只产生一轮工单。
        if self.find_by_alert(alert_id) is None:
            self.dispatch(alert_id, operator=operator)

        with store.edit(MODULE):
            round_entry = self.find_by_alert(alert_id)
            round_entry["retransmit_count"] = int(round_entry.get("retransmit_count", 0)) + 1
            first_receipt = not round_entry.get("receipt_issued")
            if first_receipt:
                round_entry["receipt_issued"] = True
                round_entry["status"] = ROUND_RECEIPT_ISSUED
                self._log(round_entry, "断线重发",
                          f"{operator}重发警情R-T{alert_id}，补发正式派单回执，沿用原工单继续办理")
            else:
                self._log(round_entry, "回执重发",
                          f"{operator}再次重发警情R-T{alert_id}，回执已存在，回传当前进度，不重复派单")
            return self._build_receipt(round_entry, retransmitted=True, first_receipt=first_receipt)

    # ── 领单与采样（按巡查范围隔离）──────────────────────────

    def claim(self, round_id: int, team: str) -> dict[str, Any]:
        """监测班领取本巡查范围内的工单。跨巡查范围领单一律拒绝。"""
        team = team.strip()
        with store.edit(MODULE):
            round_entry = self._require_round(round_id)
            segment = self._segment_of(round_entry, team)
            order = segment["work_order"]
            if order["status"] != ORDER_CREATED:
                raise RedTideDispatchError(
                    f"{team}{segment['patrol_scope']}工单（{order['sample_no']}）状态为{order['status']}，不能重复领单"
                )
            order["status"] = ORDER_CLAIMED
            order["claimed_by"] = team
            order["claimed_at"] = self._now()
            self._log(round_entry, "领取工单",
                      f"{team}领取{segment['patrol_scope']}工单{order['sample_no']}")
            return self._build_receipt(round_entry)

    def submit_sampling(
        self,
        round_id: int,
        team: str,
        *,
        readings: dict[str, str],
    ) -> dict[str, Any]:
        """领取工单的班提交实测，并把实测落到水质监测模块。

        水质监测班凭派单回执里的实际样本号接着采，因此这里复用同一编号，
        在 water_quality 里只建一条可查的实测记录，断线重试不会产生第二条。
        水质模块与派单模块分属两张表，用两个顺序事务分别提交，避免跨模块写丢失。
        """
        team = team.strip()
        readings = readings or {}
        # 事务外先做领单状态校验，读取不受事务影响。
        with store.edit(MODULE):
            round_entry = self._require_round(round_id)
            segment = self._segment_of(round_entry, team)
            order = segment["work_order"]
            if order["status"] == ORDER_CREATED:
                raise RedTideDispatchError(
                    f"{team}尚未领取{segment['patrol_scope']}工单{order['sample_no']}，不能提交实测"
                )
            if order["status"] in (ORDER_SAMPLED, ORDER_WRITTEN_OFF):
                raise RedTideDispatchError(
                    f"{team}{segment['patrol_scope']}实测已提交（{order['sample_no']}），重复提交被拦截"
                )
            dispatch_no = round_entry["dispatch_no"]
            sample_no = order["sample_no"]

        # 独立事务把实测写入水质监测模块；同一样本号只保留一条有效实测。
        with store.edit(WATER_QUALITY_MODULE):
            quality_row = self._upsert_quality_row(dispatch_no, segment, sample_no, readings)
            quality_id = quality_row["id"]

        # 再开派单事务落工单状态，重复请求在此处再次被状态机拦下。
        with store.edit(MODULE):
            round_entry = self._require_round(round_id)
            segment = self._segment_of(round_entry, team)
            order = segment["work_order"]
            if order["status"] in (ORDER_SAMPLED, ORDER_WRITTEN_OFF):
                raise RedTideDispatchError(
                    f"{team}{segment['patrol_scope']}实测已提交（{order['sample_no']}），重复提交被拦截"
                )
            order["status"] = ORDER_SAMPLED
            order["sampled_at"] = self._now()
            order["quality_id"] = quality_id
            segment["measurement"] = {
                "sample_no": sample_no,
                "quality_id": quality_id,
                "readings": dict(readings),
                "submitted_by": team,
                "submitted_at": order["sampled_at"],
            }
            self._log(round_entry, "提交实测",
                      f"{team}完成{segment['patrol_scope']}采样{sample_no}，实测已登记水质记录#{quality_id}")
            return self._build_receipt(round_entry)

    # ── 核销 ────────────────────────────────────────────────

    def write_off_segment(self, round_id: int, team: str) -> dict[str, Any]:
        """现场凭有效实测核销一个区段。

        整轮派单是否已有正式回执不影响本区段核销：只要该班已领单且实测有效，
        当班就能先办自己这一段。甲班核销不会替乙班核销另一段。
        """
        team = team.strip()
        with store.edit(MODULE):
            round_entry = self._require_round(round_id)
            segment = self._segment_of(round_entry, team)
            order = segment["work_order"]
            if order["status"] == ORDER_WRITTEN_OFF:
                raise RedTideDispatchError(
                    f"{team}{segment['patrol_scope']}已核销，无需重复办理"
                )
            if order["status"] == ORDER_CREATED:
                raise RedTideDispatchError(
                    f"派单进度冲突：{team}尚未领取{segment['patrol_scope']}工单{order['sample_no']}，不能核销"
                )
            if not self._has_valid_measurement(segment):
                raise RedTideDispatchError(
                    f"派单进度冲突：{team}{segment['patrol_scope']}缺少有效实测，"
                    f"请先凭回执样本号{order['sample_no']}完成采样再核销"
                )
            order["status"] = ORDER_WRITTEN_OFF
            segment["written_off"] = True
            segment["written_off_at"] = self._now()
            self._log(round_entry, "区段核销",
                      f"{team}凭有效实测核销{segment['patrol_scope']}（{order['sample_no']}）")
            self._refresh_round_status(round_entry)
            return self._build_receipt(round_entry)

    def write_off_round(self, round_id: int) -> dict[str, Any]:
        """整轮派单集中核销：要求两个班都已接手（领单），且两段实测都已完成。"""
        with store.edit(MODULE):
            round_entry = self._require_round(round_id)
            if round_entry["status"] == ROUND_WRITTEN_OFF:
                raise RedTideDispatchError("整轮派单已核销，无需重复办理")
            not_claimed = [
                f"{s['team']}{s['patrol_scope']}"
                for s in round_entry["segments"]
                if s["work_order"]["status"] == ORDER_CREATED
            ]
            if not_claimed:
                raise RedTideDispatchError(
                    "整轮核销被拦截：尚有未接手区段 " + "、".join(not_claimed)
                    + "，两班都领单后才能集中核销"
                )
            missing = [
                f"{s['team']}{s['patrol_scope']}"
                for s in round_entry["segments"]
                if not self._has_valid_measurement(s)
            ]
            if missing:
                raise RedTideDispatchError(
                    "整轮核销被拦截：缺少有效实测的区段 " + "、".join(missing)
                )
            for segment in round_entry["segments"]:
                segment["work_order"]["status"] = ORDER_WRITTEN_OFF
                segment["written_off"] = True
                segment.setdefault("written_off_at", self._now())
            round_entry["status"] = ROUND_WRITTEN_OFF
            self._log(round_entry, "整轮核销", "两班均已接手并完成实测，整轮派单集中核销")
            return self._build_receipt(round_entry)

    # ── 确认消散 ────────────────────────────────────────────

    def confirm_dissipation(self, alert_id: int) -> dict[str, Any]:
        """从原警情确认赤潮消散：逐段核对实际领取与后续结果。

        两段都必须有有效实测才能确认；只上报过、或只有一段查完，都会被拦下并说明
        每段的实际进度，避免把「已经上报」当成「两边都查完」。
        """
        with store.edit(MODULE):
            round_entry = self.find_by_alert(alert_id)
            if round_entry is None:
                raise RedTideDispatchError(
                    f"警情R-T{alert_id}尚无派单轮次，无法确认消散"
                )
            segment_progress = [self._segment_progress(s) for s in round_entry["segments"]]
            unfinished = [p["label"] for p in segment_progress if not p["measured"]]
            if unfinished:
                raise RedTideDispatchError(
                    "确认消散被拦截：以下区段尚无有效实测结果 " + "、".join(unfinished)
                    + "；已上报不等于两段都查完"
                )
            # 已确认过消散的警情直接回当前结果，避免重复事件和重复写状态。
            if self._require_alert(alert_id).get("status") == "已消散":
                return {
                    "ok": True,
                    "alert_id": alert_id,
                    "dispatch_no": round_entry["dispatch_no"],
                    "alert_status": "已消散",
                    "segments": segment_progress,
                    "message": f"警情R-T{alert_id}已确认消散，本次请求未重复办理",
                }

        # 警情模块是另一张表，单独事务更新，避免跨模块写丢失。
        with store.edit(RED_TIDE_MODULE):
            alert = self._require_alert(alert_id)
            alert["status"] = "已消散"
            alert["pending"] = False

        with store.edit(MODULE):
            round_entry = self._require_round(self.find_by_alert(alert_id)["id"])
            self._log(round_entry, "确认消散",
                      "两段实测齐备，警情R-T{0}确认消散".format(alert_id))
            return {
                "ok": True,
                "alert_id": alert_id,
                "dispatch_no": round_entry["dispatch_no"],
                "alert_status": "已消散",
                "segments": [self._segment_progress(s) for s in round_entry["segments"]],
                "message": f"警情R-T{alert_id}两段实测齐备，已确认消散",
            }

    # ── 内部辅助 ────────────────────────────────────────────

    def _new_segment(self, alert_id: int, spec: dict[str, str]) -> dict[str, Any]:
        return {
            "team": spec["team"],
            "patrol_scope": spec["patrol_scope"],
            "written_off": False,
            "measurement": None,
            "work_order": {
                "order_no": f"WO-RT{alert_id}-{spec['team']}",
                "sample_no": spec["sample_no"],
                "patrol_scope": spec["patrol_scope"],
                "owner_team": spec["team"],
                "status": ORDER_CREATED,
                "claimed_by": None,
                "claimed_at": None,
                "sampled_at": None,
                "quality_id": None,
            },
        }

    def _require_round(self, round_id: int) -> dict[str, Any]:
        round_entry = store.find(MODULE, round_id)
        if round_entry is None:
            raise RedTideDispatchError(f"赤潮派单轮次 {round_id} 不存在")
        return round_entry

    def _require_alert(self, alert_id: int) -> dict[str, Any]:
        alert = store.find(RED_TIDE_MODULE, alert_id)
        if alert is None:
            raise RedTideDispatchError(f"赤潮警情R-T{alert_id}不存在，无法派单")
        return alert

    def _segment_of(self, round_entry: dict[str, Any], team: str) -> dict[str, Any]:
        for segment in round_entry["segments"]:
            if segment["team"] == team:
                return segment
        raise RedTideDispatchError(
            f"{team}不在本派单的巡查班次（甲班、乙班）内，不能办理该轮工单"
        )

    def _has_valid_measurement(self, segment: dict[str, Any]) -> bool:
        measurement = segment.get("measurement")
        return bool(measurement and measurement.get("quality_id") and measurement.get("readings"))

    def _upsert_quality_row(
        self,
        dispatch_no: str,
        segment: dict[str, Any],
        sample_no: str,
        readings: dict[str, str],
    ) -> dict[str, Any]:
        """把实测写入水质监测模块；同一样本号只保留一条有效实测。"""
        quality_rows = store.rows(WATER_QUALITY_MODULE)
        existing = next(
            (r for r in quality_rows if r.get("样本编号") == sample_no),
            None,
        )
        station = readings.get("监测站点") or f"赤潮{dispatch_no}{segment['patrol_scope']}"
        payload = {
            "监测站点": station,
            "水温读数": readings.get("水温读数", ""),
            "盐度读数": readings.get("盐度读数", ""),
            "溶解氧": readings.get("溶解氧", ""),
            "pH值": readings.get("pH值", ""),
            "浊度": readings.get("浊度", ""),
            "监测时间": readings.get("监测时间") or self._now()[:10],
            "备注说明": f"赤潮派单{dispatch_no}{segment['patrol_scope']}回执实测",
        }
        if existing is not None:
            existing.update(payload)
            existing["status"] = "已采集"
            existing["pending"] = True
            return existing

        row = {"id": max((int(r.get("id", 0)) for r in quality_rows), default=0) + 1}
        row.update(payload)
        row["样本编号"] = sample_no
        row["赤潮派单号"] = dispatch_no
        row["status"] = "已采集"
        row["pending"] = True
        row["abnormal"] = False
        quality_rows.append(row)
        return row

    def _refresh_round_status(self, round_entry: dict[str, Any]) -> None:
        written = sum(1 for s in round_entry["segments"] if s.get("written_off"))
        if written == len(round_entry["segments"]):
            round_entry["status"] = ROUND_WRITTEN_OFF
        elif written > 0:
            round_entry["status"] = ROUND_PART_WRITTEN_OFF

    def _segment_progress(self, segment: dict[str, Any]) -> dict[str, Any]:
        order = segment["work_order"]
        measurement = segment.get("measurement")
        return {
            "label": f"{segment['team']}{segment['patrol_scope']}",
            "team": segment["team"],
            "patrol_scope": segment["patrol_scope"],
            "order_no": order["order_no"],
            "sample_no": order["sample_no"],
            "order_status": order["status"],
            "claimed": order["status"] != ORDER_CREATED,
            "claimed_by": order.get("claimed_by"),
            "measured": self._has_valid_measurement(segment),
            "written_off": bool(segment.get("written_off")),
            "quality_id": None if not measurement else measurement.get("quality_id"),
            "readings": None if not measurement else measurement.get("readings"),
            "todo": self._todo_of(order),
        }

    @staticmethod
    def _todo_of(order: dict[str, Any]) -> str:
        status = order["status"]
        if status == ORDER_CREATED:
            return f"待{order['owner_team']}领取工单{order['sample_no']}"
        if status == ORDER_CLAIMED:
            return f"待{order['owner_team']}凭样本号{order['sample_no']}完成采样"
        if status == ORDER_SAMPLED:
            return f"实测已提交，待{order['owner_team']}核销本区段"
        return "本区段已办结"

    def _build_receipt(
        self,
        round_entry: dict[str, Any],
        *,
        retransmitted: bool = False,
        first_receipt: bool = False,
    ) -> dict[str, Any]:
        segments = [self._segment_progress(s) for s in round_entry["segments"]]
        pending_dispatch = [s["label"] for s in segments if not s["claimed"]]
        return {
            "ok": True,
            "dispatch_no": round_entry["dispatch_no"],
            "alert_id": round_entry["alert_id"],
            "round_status": round_entry["status"],
            "receipt_issued": bool(round_entry.get("receipt_issued")),
            "retransmit_count": round_entry.get("retransmit_count", 0),
            "retransmitted": retransmitted,
            "first_receipt": first_receipt,
            "segments": segments,
            "valid_work_orders": len(segments),
            "pending_dispatch": pending_dispatch,
            "next_step": self._round_next_step(round_entry, segments),
            "events": list(round_entry.get("events", [])),
        }

    @staticmethod
    def _round_next_step(round_entry: dict[str, Any], segments: list[dict[str, Any]]) -> str:
        if round_entry["status"] == ROUND_WRITTEN_OFF:
            return "整轮已核销，可在两段实测齐备后确认赤潮消散"
        unclaimed = [s["label"] for s in segments if not s["claimed"]]
        if unclaimed:
            return "需补派/待领取区段：" + "、".join(unclaimed)
        unsampled = [s["label"] for s in segments if not s["measured"]]
        if unsampled:
            return "待完成实测区段：" + "、".join(unsampled)
        unwritten = [s["label"] for s in segments if not s["written_off"]]
        if unwritten:
            return "实测齐备，可逐段核销或整轮集中核销：" + "、".join(unwritten)
        return "两段均已核销，可确认赤潮消散"

    @staticmethod
    def _log(round_entry: dict[str, Any], action: str, detail: str) -> None:
        round_entry.setdefault("events", []).append(
            {"at": RedTideDispatchService._now(), "action": action, "detail": detail}
        )

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")


red_tide_dispatch_service = RedTideDispatchService()
