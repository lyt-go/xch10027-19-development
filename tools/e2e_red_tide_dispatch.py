"""R-T9 赤潮派单全场景端到端核对。

覆盖：
1. 初始场景：甲班已领 quality_q80 并完成一次取样，乙班工单已创建无人接手，无正式回执。
2. 两人重发同一上报：幂等恢复，工单不重复，回执指明哪段待补派。
3. 甲班在整轮无正式回执时先核销自己区段：有有效实测即可办；乙班不能被代办。
4. 乙班回原单接手后的待办：领单 → 凭 quality_q90 采样 → 核销。
5. 整轮集中核销与确认消散的前置校验。
6. 实测在 water_quality 原提交中可查，同一样本号只有一条有效记录。
"""
import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"
PASS = 0
FAIL = 0


def call(method, path, body=None, expect_status=200):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            status = resp.status
    except urllib.error.HTTPError as exc:
        status = exc.code
        payload = json.loads(exc.read().decode("utf-8"))
    ok = status == expect_status
    if not ok:
        print(f"  !! HTTP {status} != {expect_status}: {payload}")
    return ok, status, payload


def check(label, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✓ {label}")
    else:
        FAIL += 1
        print(f"  ✗ {label} {detail}")


def seg(receipt, team):
    return next(s for s in receipt["segments"] if s["team"] == team)


print("== 1. 初始场景核对 ==")
ok, _, data = call("GET", "/api/red-tide-dispatch/rounds")
check("存在 R-T9 派单轮次", ok and data["total"] == 1 and data["items"][0]["dispatch_no"] == "R-T9")
round_id = data["items"][0]["id"]

ok, _, receipt = call("GET", f"/api/red-tide-dispatch/rounds/{round_id}/receipt")
check("整轮尚无正式回执", ok and receipt["receipt_issued"] is False and receipt["round_status"] == "派单中")
check("两个班各一个有效工单", receipt["valid_work_orders"] == 2)
jia = seg(receipt, "甲班")
yi = seg(receipt, "乙班")
check("甲班已领 quality_q80 且已采样",
      jia["sample_no"] == "quality_q80" and jia["order_status"] == "已采样" and jia["claimed_by"] == "甲班")
check("甲班实测可查且含读数", jia["measured"] and jia["quality_id"] == 80 and jia["readings"]["水温读数"] == "23.6℃")
check("乙班工单已创建但无人接手",
      yi["sample_no"] == "quality_q90" and yi["order_status"] == "已创建" and yi["claimed"] is False)
check("回执指明乙班区段待补派", receipt["pending_dispatch"] == ["乙班南区段"])

ok, _, qrows = call("GET", "/api/water_quality?size=200")
q80 = [r for r in qrows["items"] if r.get("样本编号") == "quality_q80"]
check("原提交里的甲班实测可查且只有一条", ok and len(q80) == 1 and q80[0]["id"] == 80)

print("== 2. 两个值班员重发同一上报（断线恢复，幂等）==")
ok, _, r1 = call("POST", "/api/red-tide-dispatch/retransmit", {"alert_id": 9, "operator": "值班员甲"})
check("首次重发补发正式回执", ok and r1["first_receipt"] is True and r1["receipt_issued"] is True)
check("首次重发后轮次进入已回执", r1["round_status"] == "已回执" and r1["retransmit_count"] == 1)
check("重发不新建工单，仍是两个", r1["valid_work_orders"] == 2)
check("重发回执仍指向 quality_q80/quality_q90",
      seg(r1, "甲班")["sample_no"] == "quality_q80" and seg(r1, "乙班")["sample_no"] == "quality_q90")

ok, _, r2 = call("POST", "/api/red-tide-dispatch/retransmit", {"alert_id": 9, "operator": "值班员乙"})
check("二次重发幂等，只累加次数", ok and r2["first_receipt"] is False and r2["retransmit_count"] == 2)
check("二次重发仍提示乙班区段待补派", r2["pending_dispatch"] == ["乙班南区段"])

ok, _, rounds = call("GET", "/api/red-tide-dispatch/rounds")
check("重发后派单轮次仍只有一轮", rounds["total"] == 1)

print("== 3. 甲班在重发同时申请核销自己区段 ==")
ok, status, err = call("POST", f"/api/red-tide-dispatch/rounds/{round_id}/write-off-segment",
                       {"team": "甲班"}, expect_status=200)
check("甲班凭有效实测先核销成功（不依赖整轮回执完成度）", ok and seg(err, "甲班")["written_off"] is True)
check("轮次进入部分核销", err["round_status"] == "部分核销")
check("甲班核销没有替乙班办掉另一段", seg(err, "乙班")["written_off"] is False and seg(err, "乙班")["claimed"] is False)

ok, _, err2 = call("POST", f"/api/red-tide-dispatch/rounds/{round_id}/write-off-segment",
                   {"team": "甲班"})
check("甲班重复核销被拦截并说明原因", not ok and "已核销" in json.dumps(err2, ensure_ascii=False))

print("== 4. 巡查范围隔离：甲班不能替乙班领单/办理 ==")
ok, _, err = call("POST", f"/api/red-tide-dispatch/rounds/{round_id}/claim", {"team": "甲班"})
check("甲班重复领自己工单被拦截", not ok and "不能重复领单" in json.dumps(err, ensure_ascii=False))

ok, _, before = call("GET", f"/api/red-tide-dispatch/rounds/{round_id}/receipt")
ok, _, err = call("POST", f"/api/red-tide-dispatch/rounds/{round_id}/sampling",
                  {"team": "乙班", "readings": {"水温读数": "24.1℃"}})
check("乙未领单直接采样被拦截", not ok and "尚未领取" in json.dumps(err, ensure_ascii=False))
ok, _, after = call("GET", f"/api/red-tide-dispatch/rounds/{round_id}/receipt")
check("被拦截后乙班工单仍是已创建", seg(after, "乙班")["order_status"] == "已创建")

print("== 5. 乙班回原单接手：领单 → 采样 → 核销 ==")
ok, _, receipt = call("POST", f"/api/red-tide-dispatch/rounds/{round_id}/claim", {"team": "乙班"})
check("乙班领到原工单 quality_q90（不是新工单）",
      ok and seg(receipt, "乙班")["order_status"] == "已领取"
      and seg(receipt, "乙班")["order_no"] == "WO-RT9-乙班")
check("乙班待办为凭 quality_q90 采样", "quality_q90" in seg(receipt, "乙班")["todo"])

ok, _, receipt = call("POST", f"/api/red-tide-dispatch/rounds/{round_id}/sampling",
                      {"team": "乙班", "readings": {
                          "监测站点": "东海赤潮监控区南区段",
                          "水温读数": "24.1℃", "盐度读数": "31.8psu",
                          "溶解氧": "5.6mg/L", "pH值": "7.92", "浊度": "16.2NTU",
                          "监测时间": "2026-12-03"}})
check("乙班凭回执样本号完成采样", ok and seg(receipt, "乙班")["measured"] is True)
q90_id = seg(receipt, "乙班")["quality_id"]
check("乙班实测登记到水质模块并回传 quality_id", isinstance(q90_id, int))

ok, _, err = call("POST", f"/api/red-tide-dispatch/rounds/{round_id}/sampling",
                  {"team": "乙班", "readings": {"水温读数": "99.9℃"}})
check("乙班重复采样被拦截，不会产生第二条实测", not ok and "重复提交" in json.dumps(err, ensure_ascii=False))

ok, _, qrows = call("GET", "/api/water_quality?size=200")
q90 = [r for r in qrows["items"] if r.get("样本编号") == "quality_q90"]
check("water_quality 中 quality_q90 只有一条有效记录", len(q90) == 1 and q90[0]["id"] == q90_id)
check("quality_q90 读数为首次提交内容，未被重复请求覆盖", q90[0]["水温读数"] == "24.1℃")
q80 = [r for r in qrows["items"] if r.get("样本编号") == "quality_q80"]
check("quality_q80 仍只有一条且读数保持甲班原实测", len(q80) == 1 and q80[0]["水温读数"] == "23.6℃")

ok, _, receipt = call("POST", f"/api/red-tide-dispatch/rounds/{round_id}/write-off-segment",
                      {"team": "乙班"})
check("乙班核销自己区段成功", ok and seg(receipt, "乙班")["written_off"] is True)
check("两段核销后轮次自动成为整轮核销", receipt["round_status"] == "整轮核销")

print("== 6. 整轮集中核销与确认消散的校验 ==")
# 另建一轮新警情，验证整轮核销要求两班都接手
ok, _, created = call("POST", "/api/red-tide-dispatch/dispatch", {"alert_id": 4, "operator": "值班员"})
check("新警情派单成功，每段一个工单", ok and created["created"] is True and created["valid_work_orders"] == 2)
new_id = next(r["id"] for r in (call("GET", "/api/red-tide-dispatch/rounds")[2]["items"]) if r["alert_id"] == 4)

ok, _, err = call("POST", f"/api/red-tide-dispatch/rounds/{new_id}/write-off-round")
check("两班均未接手时整轮核销被拦截", not ok and "未接手" in json.dumps(err, ensure_ascii=False))

call("POST", f"/api/red-tide-dispatch/rounds/{new_id}/claim", {"team": "甲班"})
ok, _, err = call("POST", f"/api/red-tide-dispatch/rounds/{new_id}/write-off-round")
check("仅甲班接手时整轮核销仍被拦截并点名乙班", not ok and "乙班南区段" in json.dumps(err, ensure_ascii=False))

# 对 R-T9 在两段实测齐备前尝试确认消散的反面案例：用新警情（无实测）
ok, _, err = call("POST", "/api/red-tide-dispatch/confirm-dissipation/4")
check("无实测结果时确认消散被拦截", not ok and "已上报不等于两段都查完" in json.dumps(err, ensure_ascii=False))

ok, _, result = call("POST", "/api/red-tide-dispatch/confirm-dissipation/9")
check("R-T9 两段实测齐备，确认消散成功", ok and result["alert_status"] == "已消散")
check("消散结果逐段区分两班实际领取与结果",
      all(s["claimed"] and s["measured"] for s in result["segments"])
      and {s["team"] for s in result["segments"]} == {"甲班", "乙班"})

ok, _, alert = call("GET", "/api/red_tide_alert/9")
check("原警情状态已更新为已消散", ok and alert["status"] == "已消散" and alert["pending"] is False)

print("== 7. 重复派单与未知警情防护 ==")
ok, _, again = call("POST", "/api/red-tide-dispatch/dispatch", {"alert_id": 9, "operator": "值班员"})
check("对已派单警情再次派单不新建轮次", ok and again["created"] is False)
ok, _, rounds = call("GET", "/api/red-tide-dispatch/rounds")
check("派单轮次总数保持 2", rounds["total"] == 2)
ok, _, err = call("POST", "/api/red-tide-dispatch/dispatch", {"alert_id": 999})
check("未知警情派单被拒绝", not ok and "不存在" in json.dumps(err, ensure_ascii=False))
ok, _, err = call("POST", "/api/red-tide-dispatch/rounds/999/claim", {"team": "甲班"})
check("未知轮次领单被拒绝", not ok and "不存在" in json.dumps(err, ensure_ascii=False))
ok, _, err = call("POST", f"/api/red-tide-dispatch/rounds/{round_id}/claim", {"team": "丙班"})
check("非巡查班次领单被拒绝", not ok and "巡查班次" in json.dumps(err, ensure_ascii=False))

print("== 8. 边界与幂等补强 ==")
# 服务端无落地轮次时重发：补建一轮，不报错、不产生多轮
ok, _, receipt = call("POST", "/api/red-tide-dispatch/retransmit",
                      {"alert_id": 2, "operator": "值班员"})
check("无轮次警情重发自动补建派单", ok and receipt["retransmit_count"] == 1)
ok, _, rounds = call("GET", "/api/red-tide-dispatch/rounds")
check("补建后该警情只有一轮派单",
      sum(1 for r in rounds["items"] if r["alert_id"] == 2) == 1)
ok, _, again = call("POST", "/api/red-tide-dispatch/retransmit",
                    {"alert_id": 2, "operator": "值班员"})
check("补建轮次再次重发仍幂等", ok and again["retransmit_count"] == 2)
ok, _, rounds = call("GET", "/api/red-tide-dispatch/rounds")
check("轮次总数保持 3 未膨胀", rounds["total"] == 3)

# 重复确认消散幂等
ok, _, once = call("POST", "/api/red-tide-dispatch/confirm-dissipation/9")
ok, _, twice = call("POST", "/api/red-tide-dispatch/confirm-dissipation/9")
check("重复确认消散不报错且仍为已消散",
      ok and twice["alert_status"] == "已消散" and "未重复办理" in twice["message"])

# 重复整轮核销被拦截
ok, _, err = call("POST", f"/api/red-tide-dispatch/rounds/{round_id}/write-off-round")
check("对已整轮核销的轮次重复核销被拦截",
      not ok and "无需重复办理" in json.dumps(err, ensure_ascii=False))

print()
print(f"结果：通过 {PASS} 项，失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
