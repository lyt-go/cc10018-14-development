import { request } from './client'

/** 赤潮派查单（后端 /api/red-tide/dispatch 返回结构）。 */
export type DispatchOrder = {
  id: number
  dispatch_no: string
  red_tide_id: number
  sea_area: string
  algae?: string
  status: '待受理' | '已受理'
  submitted_by?: string
  created_at?: string
  accepted: boolean
  accepted_at?: string | null
  accepted_by?: string | null
  pollution_id?: number | null
  receipt_no?: string | null
  event_status?: string
  batch_closed?: boolean
  guidance?: string
  available_action?: 'wait_acceptance' | 'continue_investigation' | 'none'
}

export type DispatchListResult = {
  items: DispatchOrder[]
  total: number
}

export type DispatchEventResult = {
  dispatched: boolean
  order: DispatchOrder | null
  message: string
}

type DispatchMutationResult = {
  ok: boolean
  message: string
  order?: DispatchOrder | null
  pollution?: Record<string, unknown> | null
}

/** 值班员从赤潮记录提交派查单（后端按事件幂等，重试只恢复原编号）。 */
export async function submitDispatch(red_tide_id: number, submitted_by?: string): Promise<DispatchMutationResult> {
  const response = await request('/api/red-tide/dispatch', {
    method: 'POST',
    body: JSON.stringify({ red_tide_id, submitted_by }),
  })
  return await response.json()
}

/** 污染源排查现场按派查编号受理。 */
export async function acceptDispatch(
  dispatch_no: string,
  accepted_by: string,
  sea_area?: string,
): Promise<DispatchMutationResult> {
  const response = await request('/api/red-tide/dispatch/accept', {
    method: 'POST',
    body: JSON.stringify({ dispatch_no, accepted_by, sea_area }),
  })
  return await response.json()
}

/** 关闭异常批次（受理回执仍留存）。 */
export async function closeDispatchBatch(entry_id: number, note?: string): Promise<DispatchMutationResult> {
  const response = await request(`/api/pollution-source/dispatch-batch/${entry_id}/close`, {
    method: 'POST',
    body: JSON.stringify({ note }),
  })
  return await response.json()
}

export async function listDispatch(status?: string): Promise<DispatchListResult> {
  const query = status ? `?status=${encodeURIComponent(status)}` : ''
  const response = await request(`/api/red-tide/dispatch${query}`)
  if (!response.ok) throw new Error('派查单读取失败')
  return await response.json()
}

export async function getDispatchByEvent(red_tide_id: number): Promise<DispatchEventResult> {
  const response = await request(`/api/red-tide/dispatch/by-event/${red_tide_id}`)
  if (!response.ok) throw new Error('派查状态读取失败')
  return await response.json()
}
