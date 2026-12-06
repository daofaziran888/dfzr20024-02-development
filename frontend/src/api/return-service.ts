/** 归还工作台接口：归还验收（馆员）与上架交接（库房）两个独立事实。 */
import { request } from './client'

export type StoreLocation = {
  id: number
  库房编号: string
  架号: string
  层号: string
  临时交接位?: boolean
}

export type ReceiptBrief = {
  回执id: number
  实归册数: number
  保存情况: string
  签收人: string
  签收时间: string
}

export type HandoverBrief = {
  交接单id: number
  册数: number
  状态: string
  目标位置: StoreLocation | null
  实际上架位置: StoreLocation | null
  暂存位置: StoreLocation | null
  领取人: string
  上架签收时间: string
}

export type WorkbenchItem = {
  调阅单id: number
  古籍编号: string
  调阅人: string
  借出日期: string
  借出册数: number
  已归册数: number
  待上架册数: number
  在外未归册数: number
  归还状态: string
  原库房位置: StoreLocation | null
  回执: ReceiptBrief[]
  交接单: HandoverBrief[]
}

export type WorkbenchResult = {
  items: WorkbenchItem[]
  open_handover_count: number
  receipt_count: number
}

export type HandoverRow = {
  id: number
  来源调阅单id: number
  来源回执id: number
  古籍编号: string
  册数: number
  状态: string
  目标库房位置: StoreLocation | null
  实际上架位置: StoreLocation | null
  暂存位置: StoreLocation | null
  领取人: string
  领取时间: string
  上架签收人: string
  上架签收时间: string
}

export type AvailabilityRow = {
  馆藏编号: string
  书名: string
  总册数: number
  在借册数: number
  待上架册数: number
  可借册数: number
}

export type ConflictResult = {
  ok: boolean
  message: string
  can_continue: boolean
  blockers: { 交接单id: number; 状态: string; 领取人: string; 领取时间: string }[]
  target: StoreLocation | null
}

type MutationResult<T> = { ok: boolean; message: string; entry?: T; data?: unknown }

async function postJson<T>(path: string, body: Record<string, unknown>): Promise<MutationResult<T>> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  if (!response.ok) throw new Error('归还工作台请求失败')
  return await response.json()
}

export async function loadWorkbench(): Promise<WorkbenchResult> {
  const response = await request('/api/return/workbench')
  if (!response.ok) throw new Error('归还工作台数据读取失败')
  return await response.json()
}

export async function loadHandovers(status?: string): Promise<HandoverRow[]> {
  const query = status ? `?status=${encodeURIComponent(status)}` : ''
  const response = await request(`/api/return/handovers${query}`)
  if (!response.ok) throw new Error('上架交接单读取失败')
  return await response.json()
}

export async function loadAvailability(): Promise<AvailabilityRow[]> {
  const response = await request('/api/return/availability')
  if (!response.ok) throw new Error('可借册数读取失败')
  return await response.json()
}

export async function loadStorage(): Promise<Record<string, unknown>[]> {
  const response = await request('/api/storage?size=200')
  if (!response.ok) throw new Error('库房架位读取失败')
  const page = await response.json()
  return page.items
}

/** 馆员签收归还，client_token 保证中断重试不重复产生回执与待办。 */
export async function receiveReturn(input: {
  lend_id: number
  returned_count: number
  condition: string
  librarian: string
  client_token: string
}): Promise<MutationResult<unknown>> {
  return postJson('/api/return/receive', input)
}

export function claimHandover(id: number, keeper: string) {
  return postJson<HandoverRow>(`/api/return/handovers/${id}/claim`, { keeper })
}

export function shelveHandover(id: number, keeper: string, location_id?: number) {
  return postJson<HandoverRow>(`/api/return/handovers/${id}/shelve`, { keeper, location_id })
}

export function reassignHandover(id: number, new_location_id: number, keeper: string) {
  return postJson<HandoverRow>(`/api/return/handovers/${id}/reassign`, { new_location_id, keeper })
}

export function tempHolding(id: number, temp_location_id: number, keeper: string) {
  return postJson<HandoverRow>(`/api/return/handovers/${id}/temp-holding`, { temp_location_id, keeper })
}

export async function checkConflicts(id: number): Promise<ConflictResult> {
  const response = await request(`/api/return/handovers/${id}/conflicts`)
  if (!response.ok) throw new Error('架位冲突核对失败')
  return await response.json()
}
