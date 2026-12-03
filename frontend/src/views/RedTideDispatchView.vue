<template>
  <section class="page dispatch-page">
    <header class="page-head">
      <div>
        <h2>赤潮派单与断线恢复</h2>
        <p class="page-desc">
          赤潮上报按巡查范围派单到两个监测班，每段只保留一个有效工单；断线重发沿用原轮次补发派单回执，
          水质监测班凭回执样本号继续采样，区段可凭有效实测先核销，两段齐备后才能确认消散。
        </p>
      </div>
    </header>

    <!-- 上报与断线重发工具条 -->
    <form class="dispatch-toolbar" @submit.prevent>
      <label class="toolbar-field">
        <span>赤潮警情号（R-T）</span>
        <input v-model.number="alertId" data-testid="dispatch-alert-id" type="number" min="1" />
      </label>
      <label class="toolbar-field">
        <span>值班员</span>
        <input v-model="operator" data-testid="dispatch-operator" type="text" />
      </label>
      <button class="btn primary" data-testid="dispatch-submit" type="button" :disabled="busy" @click="onDispatch">
        上报并派单
      </button>
      <button class="btn" data-testid="dispatch-retransmit" type="button" :disabled="busy" @click="onRetransmit">
        断线重发（恢复原上报）
      </button>
      <button class="btn ghost" type="button" :disabled="busy" @click="reload">刷新进度</button>
    </form>

    <p v-if="feedback.ok" class="feedback ok" data-testid="dispatch-feedback-ok">{{ feedback.text }}</p>
    <p v-else-if="feedback.text" class="feedback err" data-testid="dispatch-feedback-err">{{ feedback.text }}</p>

    <!-- 派单轮次选择 -->
    <div class="round-switch">
      <span class="switch-label">派单轮次：</span>
      <button
        v-for="round in rounds"
        :key="round.id"
        class="round-chip"
        :class="{ active: round.id === selectedRoundId }"
        type="button"
        @click="selectRound(round.id)"
      >
        {{ round.dispatch_no }} · {{ round.status }}
      </button>
      <span v-if="!rounds.length" class="muted">暂无派单轮次</span>
    </div>

    <template v-if="receipt">
      <!-- 回执总览 -->
      <div class="receipt-panel">
        <div class="receipt-head">
          <h3 class="dash-title">赤潮派单回执 · {{ receipt.dispatch_no }}</h3>
          <span class="status-tag" :class="roundStatusClass">{{ receipt.round_status }}</span>
        </div>
        <div class="receipt-grid">
          <article class="receipt-item">
            <span class="receipt-label">正式回执</span>
            <strong>{{ receipt.receipt_issued ? '已补发' : '回包中断，待重发' }}</strong>
          </article>
          <article class="receipt-item">
            <span class="receipt-label">重发次数</span>
            <strong>{{ receipt.retransmit_count }}</strong>
          </article>
          <article class="receipt-item">
            <span class="receipt-label">有效工单</span>
            <strong>{{ receipt.valid_work_orders }} 个（每段一个）</strong>
          </article>
          <article class="receipt-item wide">
            <span class="receipt-label">待补派/待领取区段</span>
            <strong>{{ receipt.pending_dispatch.length ? receipt.pending_dispatch.join('、') : '无' }}</strong>
          </article>
          <article class="receipt-item wide">
            <span class="receipt-label">下一步</span>
            <strong>{{ receipt.next_step }}</strong>
          </article>
        </div>
        <div class="receipt-actions">
          <button class="btn" type="button" :disabled="busy" @click="onWriteOffRound">整轮集中核销</button>
          <button class="btn primary" type="button" :disabled="busy" @click="onConfirmDissipation">
            从原警情确认消散
          </button>
        </div>
      </div>

      <!-- 两个区段的工单卡片 -->
      <div class="segment-grid">
        <article v-for="segment in receipt.segments" :key="segment.team" class="segment-card" :class="cardClass(segment)">
          <header class="segment-head">
            <div>
              <strong>{{ segment.label }}</strong>
              <span class="muted">巡查范围：{{ segment.patrol_scope }}</span>
            </div>
            <span class="status-tag" :class="orderStatusClass(segment)">{{ segment.order_status }}</span>
          </header>
          <dl class="segment-meta">
            <div><dt>工单号</dt><dd>{{ segment.order_no }}</dd></div>
            <div><dt>回执样本号</dt><dd>{{ segment.sample_no }}</dd></div>
            <div><dt>领取班组</dt><dd>{{ segment.claimed_by ?? '尚未领取' }}</dd></div>
            <div><dt>水质实测记录</dt><dd>{{ segment.quality_id ? `#${segment.quality_id}` : '未登记' }}</dd></div>
          </dl>

          <div v-if="segment.readings" class="measurement-box" data-testid="measurement">
            <h4>原提交实测（可查）</h4>
            <ul>
              <li v-for="(value, key) in segment.readings" :key="key">
                <span>{{ key }}</span><strong>{{ value }}</strong>
              </li>
            </ul>
          </div>
          <p v-else class="muted">该段尚无实测，须先领取工单再凭样本号采样。</p>

          <p class="todo-line">待办：{{ segment.todo }}</p>

          <div class="segment-actions">
            <button
              v-if="segment.order_status === '已创建'"
              class="btn primary"
              type="button"
              :disabled="busy"
              @click="onClaim(segment.team)"
            >
              {{ segment.team }}领取工单
            </button>
            <button
              v-if="segment.order_status === '已领取'"
              class="btn primary"
              type="button"
              :disabled="busy"
              @click="openSampling(segment.team)"
            >
              凭 {{ segment.sample_no }} 提交实测
            </button>
            <button
              v-if="segment.order_status === '已采样'"
              class="btn"
              type="button"
              :disabled="busy"
              @click="onWriteOffSegment(segment.team)"
            >
              核销本区段
            </button>
            <span v-if="segment.order_status === '已核销'" class="done-text">本区段已办结</span>
          </div>
        </article>
      </div>

      <!-- 事件时间线 -->
      <div class="timeline-panel">
        <h3 class="dash-title">办理轨迹</h3>
        <ul class="event-list">
          <li v-for="(event, idx) in receipt.events" :key="idx">
            <span class="event-time">{{ event.at }}</span>
            <span class="event-action">{{ event.action }}</span>
            <span class="event-detail">{{ event.detail }}</span>
          </li>
        </ul>
      </div>
    </template>

    <!-- 采样录入弹窗 -->
    <div v-if="sampling.open" class="modal-backdrop" data-testid="sampling-modal">
      <form class="modal" @submit.prevent="submitSamplingForm">
        <h3>提交实测 · {{ sampling.team }}（{{ sampling.sampleNo }}）</h3>
        <p class="muted">水质监测班凭赤潮派单回执样本号继续采样，提交后写入水质监测模块。</p>
        <label v-for="field in samplingFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="sampling.readings[field]" :data-testid="`sampling-${field}`" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="sampling.open = false">取消</button>
          <button class="btn primary" type="submit" :disabled="busy">确认提交实测</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  claimWorkOrder,
  confirmDissipation,
  dispatchRedTide,
  getDispatchReceipt,
  listDispatchRounds,
  retransmitDispatch,
  submitSampling,
  writeOffRound,
  writeOffSegment,
} from '@/api/dispatch-service'
import type { DispatchReceipt, DispatchRound, DispatchSegment } from '@/api/dispatch-service'

const rounds = ref<DispatchRound[]>([])
const selectedRoundId = ref<number | null>(null)
const receipt = ref<DispatchReceipt | null>(null)
const alertId = ref(9)
const operator = ref('值班员')
const busy = ref(false)
const feedback = ref<{ ok: boolean; text: string }>({ ok: true, text: '' })

const samplingFields = ['监测站点', '水温读数', '盐度读数', '溶解氧', 'pH值', '浊度', '监测时间']
const sampling = ref<{
  open: boolean
  team: string
  sampleNo: string
  readings: Record<string, string>
}>({ open: false, team: '', sampleNo: '', readings: {} })

const roundStatusClass = computed(() => {
  const status = receipt.value?.round_status ?? ''
  if (status === '整轮核销') return 'st-done'
  if (status === '部分核销') return 'st-partial'
  if (status === '已回执') return 'st-ok'
  return 'st-pending'
})

function orderStatusClass(segment: DispatchSegment): string {
  if (segment.order_status === '已核销') return 'st-done'
  if (segment.order_status === '已采样') return 'st-ok'
  if (segment.order_status === '已领取') return 'st-partial'
  return 'st-pending'
}

function cardClass(segment: DispatchSegment): string {
  if (segment.written_off) return 'card-done'
  if (segment.measured) return 'card-measured'
  if (segment.claimed) return 'card-claimed'
  return 'card-created'
}

function setFeedback(ok: boolean, text: string) {
  feedback.value = { ok, text }
}

async function runAction(action: () => Promise<unknown>, successText: string) {
  busy.value = true
  try {
    await action()
    setFeedback(true, successText)
    await reload()
  } catch (error) {
    setFeedback(false, error instanceof Error ? error.message : '操作失败')
  } finally {
    busy.value = false
  }
}

async function reload() {
  const list = await listDispatchRounds()
  rounds.value = list.items
  if (!rounds.value.some((round) => round.id === selectedRoundId.value)) {
    selectedRoundId.value = rounds.value[0]?.id ?? null
  }
  if (selectedRoundId.value !== null) {
    receipt.value = await getDispatchReceipt(selectedRoundId.value)
  } else {
    receipt.value = null
  }
}

function selectRound(roundId: number) {
  selectedRoundId.value = roundId
  setFeedback(true, '')
  void reload()
}

function onDispatch() {
  void runAction(
    () => dispatchRedTide(Number(alertId.value), operator.value || '值班员'),
    '派单请求已处理：同一警情重复上报会沿用原轮次，不重复建工单',
  )
}

function onRetransmit() {
  void runAction(
    () => retransmitDispatch(Number(alertId.value), operator.value || '值班员'),
    '断线重发完成：已恢复原上报并补发派单回执，按回执待补派区段继续办理',
  )
}

function onClaim(team: string) {
  if (selectedRoundId.value === null) return
  void runAction(
    () => claimWorkOrder(selectedRoundId.value as number, team),
    `${team}已领取本巡查范围工单`,
  )
}

function openSampling(team: string) {
  const segment = receipt.value?.segments.find((item) => item.team === team)
  if (!segment) return
  sampling.value = {
    open: true,
    team,
    sampleNo: segment.sample_no,
    readings: Object.fromEntries(samplingFields.map((field) => [field, ''])),
  }
}

function submitSamplingForm() {
  if (selectedRoundId.value === null) return
  const { team, readings } = sampling.value
  sampling.value.open = false
  void runAction(
    () => submitSampling(selectedRoundId.value as number, team, readings),
    `${team}实测已提交并写入水质监测模块`,
  )
}

function onWriteOffSegment(team: string) {
  if (selectedRoundId.value === null) return
  void runAction(
    () => writeOffSegment(selectedRoundId.value as number, team),
    `${team}区段凭有效实测核销完成`,
  )
}

function onWriteOffRound() {
  if (selectedRoundId.value === null) return
  void runAction(
    () => writeOffRound(selectedRoundId.value as number),
    '整轮核销请求已处理',
  )
}

async function onConfirmDissipation() {
  if (!receipt.value) return
  busy.value = true
  try {
    const result = await confirmDissipation(receipt.value.alert_id)
    setFeedback(true, result.message)
    await reload()
  } catch (error) {
    setFeedback(false, error instanceof Error ? error.message : '确认消散失败')
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void reload().catch((error: unknown) => {
    setFeedback(false, error instanceof Error ? error.message : '派单数据读取失败')
  })
})
</script>

<style scoped>
.dispatch-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 12px;
}
.toolbar-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
}
.toolbar-field input {
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  min-width: 140px;
}
.feedback {
  border-radius: 6px;
  padding: 8px 12px;
  font-size: 13px;
  margin: 0 0 12px;
}
.feedback.ok {
  background: #e8f8f0;
  color: #1e7d4f;
  border: 1px solid #a9dfbf;
}
.feedback.err {
  background: #fde8e8;
  color: #c0392b;
  border: 1px solid #f5b7b1;
}
.round-switch {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.switch-label {
  font-size: 13px;
  color: var(--muted);
}
.round-chip {
  border: 1px solid var(--border);
  background: #fff;
  border-radius: 999px;
  padding: 4px 12px;
  font-size: 12px;
  cursor: pointer;
}
.round-chip.active {
  background: var(--brand);
  border-color: var(--brand);
  color: #fff;
}
.muted {
  color: var(--muted);
  font-size: 12px;
}
.receipt-panel,
.timeline-panel {
  background: linear-gradient(135deg, #e8f4fd 0%, #f0f8ff 100%);
  border: 1px solid #bdd7ee;
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 16px;
}
.receipt-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.receipt-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}
.receipt-item {
  background: #fff;
  border-radius: 6px;
  padding: 10px 12px;
  border-left: 3px solid #3498db;
}
.receipt-item.wide {
  grid-column: 1 / -1;
}
.receipt-label {
  display: block;
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 4px;
}
.receipt-actions {
  display: flex;
  gap: 8px;
  margin-top: 12px;
}
.segment-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}
.segment-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px;
  border-left-width: 4px;
}
.card-created { border-left-color: #95a5a6; }
.card-claimed { border-left-color: #f39c12; }
.card-measured { border-left-color: #3498db; }
.card-done { border-left-color: #27ae60; }
.segment-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 10px;
}
.segment-head strong {
  display: block;
  font-size: 15px;
}
.status-tag {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 999px;
  white-space: nowrap;
}
.st-pending { background: #f5f5f5; color: #7f8c8d; }
.st-partial { background: #fef5e7; color: #e67e22; }
.st-ok { background: #e8f4fd; color: #2980b9; }
.st-done { background: #e8f8f0; color: #27ae60; }
.segment-meta {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px 10px;
  margin: 0 0 10px;
  font-size: 12px;
}
.segment-meta dt {
  color: var(--muted);
}
.segment-meta dd {
  margin: 2px 0 0;
  font-weight: 600;
}
.measurement-box {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 8px 10px;
  margin-bottom: 10px;
}
.measurement-box h4 {
  margin: 0 0 6px;
  font-size: 12px;
  color: #1a5276;
}
.measurement-box ul {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px 10px;
}
.measurement-box li {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
}
.measurement-box li span {
  color: var(--muted);
}
.todo-line {
  font-size: 12px;
  color: #b9770e;
  background: #fef9e7;
  border-radius: 4px;
  padding: 6px 8px;
  margin: 0 0 10px;
}
.segment-actions {
  display: flex;
  gap: 8px;
}
.done-text {
  font-size: 12px;
  color: #27ae60;
  font-weight: 600;
}
.event-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.event-list li {
  display: flex;
  gap: 10px;
  font-size: 12px;
  background: #fff;
  border-radius: 4px;
  padding: 6px 8px;
}
.event-time {
  color: var(--muted);
  font-family: monospace;
  white-space: nowrap;
}
.event-action {
  font-weight: 700;
  color: #1a5276;
  min-width: 64px;
}
.event-detail {
  color: #374151;
}
</style>
