import { request } from './client'

/** 派单区段（一个监测班对应一个巡查区段、一个有效工单） */
export type DispatchSegment = {
  label: string
  team: string
  patrol_scope: string
  order_no: string
  sample_no: string
  order_status: string
  claimed: boolean
  claimed_by: string | null
  measured: boolean
  written_off: boolean
  quality_id: number | null
  readings: Record<string, string> | null
  todo: string
}

export type DispatchEvent = {
  at: string
  action: string
  detail: string
}

export type DispatchReceipt = {
  ok: boolean
  dispatch_no: string
  alert_id: number
  round_status: string
  receipt_issued: boolean
  retransmit_count: number
  retransmitted?: boolean
  first_receipt?: boolean
  created?: boolean
  message?: string
  segments: DispatchSegment[]
  valid_work_orders: number
  pending_dispatch: string[]
  next_step: string
  events: DispatchEvent[]
}

export type DispatchRound = {
  id: number
  alert_id: number
  dispatch_no: string
  status: string
  receipt_issued: boolean
  retransmit_count: number
  created_at: string
  events: DispatchEvent[]
  segments: DispatchSegment[]
}

export type DissipationResult = {
  ok: boolean
  alert_id: number
  dispatch_no: string
  alert_status: string
  segments: DispatchSegment[]
  message: string
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) {
    const detail = (payload as { detail?: string }).detail
    throw new Error(detail ?? `接口返回 ${response.status}，操作未生效`)
  }
  return payload as T
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  const payload = await response.json()
  if (!response.ok) {
    const detail = (payload as { detail?: string }).detail
    throw new Error(detail ?? `接口返回 ${response.status}`)
  }
  return payload as T
}

/** 上报赤潮并派单到两个班；重复上报沿用原轮次，不重复建工单 */
export function dispatchRedTide(alertId: number, operator: string) {
  return postJson<DispatchReceipt>('/api/red-tide-dispatch/dispatch', {
    alert_id: alertId,
    operator,
  })
}

/** 断线后恢复原上报：补发派单回执，回传每段当前进度与待补派区段 */
export function retransmitDispatch(alertId: number, operator: string) {
  return postJson<DispatchReceipt>('/api/red-tide-dispatch/retransmit', {
    alert_id: alertId,
    operator,
  })
}

export function listDispatchRounds() {
  return getJson<{ items: DispatchRound[]; total: number }>(
    '/api/red-tide-dispatch/rounds',
  )
}

export function getDispatchReceipt(roundId: number) {
  return getJson<DispatchReceipt>(
    `/api/red-tide-dispatch/rounds/${roundId}/receipt`,
  )
}

export function claimWorkOrder(roundId: number, team: string) {
  return postJson<DispatchReceipt>(
    `/api/red-tide-dispatch/rounds/${roundId}/claim`,
    { team },
  )
}

export function submitSampling(
  roundId: number,
  team: string,
  readings: Record<string, string>,
) {
  return postJson<DispatchReceipt>(
    `/api/red-tide-dispatch/rounds/${roundId}/sampling`,
    { team, readings },
  )
}

export function writeOffSegment(roundId: number, team: string) {
  return postJson<DispatchReceipt>(
    `/api/red-tide-dispatch/rounds/${roundId}/write-off-segment`,
    { team },
  )
}

export function writeOffRound(roundId: number) {
  return postJson<DispatchReceipt>(
    `/api/red-tide-dispatch/rounds/${roundId}/write-off-round`,
    {},
  )
}

export function confirmDissipation(alertId: number) {
  return postJson<DissipationResult>(
    `/api/red-tide-dispatch/confirm-dissipation/${alertId}`,
    {},
  )
}
