import { ref } from 'vue'

/**
 * 值班员点击派查后断线的本地恢复：
 * 请求未送达时按赤潮事件身份暂存待确认派查；重联网后由控制台统一“重试恢复”。
 * 后端对同一事件幂等，重试只会恢复原派查编号，不会另开有效派查。
 */
const STORAGE_KEY = 'red-tide-dispatch-pending-v1'

export type PendingDispatch = {
  red_tide_id: number
  sea_area: string
  submitted_by: string
  saved_at: string
}

function readPending(): PendingDispatch[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? (parsed as PendingDispatch[]) : []
  } catch {
    return []
  }
}

function writePending(items: PendingDispatch[]) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(items))
}

const pendingItems = ref<PendingDispatch[]>(readPending())

export function usePendingDispatch() {
  function savePending(item: Omit<PendingDispatch, 'saved_at'>) {
    const items = readPending().filter((row) => row.red_tide_id !== item.red_tide_id)
    const next = [...items, { ...item, saved_at: new Date().toLocaleString() }]
    writePending(next)
    pendingItems.value = next
  }

  function removePending(red_tide_id: number) {
    const next = readPending().filter((row) => row.red_tide_id !== red_tide_id)
    writePending(next)
    pendingItems.value = next
  }

  return {
    pendingItems,
    savePending,
    removePending,
  }
}
