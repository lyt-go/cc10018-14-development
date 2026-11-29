<template>
  <section class="dispatch-console" :data-testid="`dispatch-console-${mode}`">
    <header class="dispatch-head">
      <h3>{{ mode === 'red-tide' ? '派查续办（值班台）' : '赤潮派查受理（现场台）' }}</h3>
      <button class="btn ghost" type="button" data-testid="dispatch-refresh" @click="reload">
        刷新派查状态
      </button>
    </header>

    <!-- 断线恢复：响应中断期间暂存的派查，重联网后统一重试，后端按事件幂等只恢复原编号 -->
    <div v-if="mode === 'red-tide' && pendingItems.length" class="dispatch-banner" data-testid="dispatch-recovery">
      <p>
        检测到 {{ pendingItems.length }} 条派查提交中断后未确认结果。重联网后请逐条重试，
        系统只会恢复原派查编号，不会重复开单。
      </p>
      <ul class="recovery-list">
        <li v-for="item in pendingItems" :key="item.red_tide_id" class="recovery-item">
          <span>赤潮事件 #{{ item.red_tide_id }}（{{ item.sea_area }}，{{ item.saved_at }}）</span>
          <span class="recovery-actions">
            <button class="link" type="button" @click="retryPending(item)">重试恢复</button>
            <button class="link danger" type="button" @click="removePending(item.red_tide_id)">清除标记</button>
          </span>
        </li>
      </ul>
    </div>

    <p v-if="errorMessage" class="error-text" data-testid="dispatch-error">{{ errorMessage }}</p>
    <p v-if="infoMessage" class="info-text" data-testid="dispatch-info">{{ infoMessage }}</p>

    <table v-if="orders.length" class="data-table dispatch-table">
      <thead>
        <tr>
          <th>派查编号</th>
          <th>关联赤潮</th>
          <th>海域</th>
          <th>派查状态</th>
          <th>事件当前状态</th>
          <th>现场接手人/回执</th>
          <th>恢复指引与可执行操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="order in orders" :key="order.id" :data-testid="`dispatch-row-${order.id}`">
          <td>{{ order.dispatch_no }}</td>
          <td>#{{ order.red_tide_id }}（{{ order.algae || '赤潮事件' }}）</td>
          <td>{{ order.sea_area }}</td>
          <td>
            <span :class="order.accepted ? 'tag ok' : 'tag pending'">{{ order.status }}</span>
          </td>
          <td>{{ order.event_status }}</td>
          <td>
            <template v-if="order.accepted">
              {{ order.accepted_by }}<br />
              <span class="receipt">回执 {{ order.receipt_no }}</span>
            </template>
            <span v-else class="muted">尚未受理</span>
          </td>
          <td class="dispatch-guidance">
            <p>{{ order.guidance }}</p>
            <div class="row-actions">
              <!-- 现场台：待受理且事件仍活跃时才能接手；已消散未受理不可操作 -->
              <template v-if="mode === 'field'">
                <button
                  v-if="!order.accepted && order.available_action === 'wait_acceptance'"
                  class="link"
                  type="button"
                  :data-testid="`accept-${order.id}`"
                  @click="openAccept(order)"
                >
                  受理接手
                </button>
                <button
                  v-if="order.accepted && order.pollution_id && !order.batch_closed"
                  class="link danger"
                  type="button"
                  :data-testid="`close-batch-${order.id}`"
                  @click="closeBatch(order)"
                >
                  关闭异常批次
                </button>
                <span v-if="order.accepted && order.batch_closed" class="muted">
                  批次已关闭，回执留存
                </span>
              </template>
              <!-- 值班台：已受理提示继续调查；未受理只能等待，不允许重复派单 -->
              <span v-else class="muted">
                {{ order.available_action === 'continue_investigation' ? '现场调查中，等待排查结果' : '等待现场受理' }}
              </span>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-else class="empty-state">暂无派查单。{{ mode === 'red-tide' ? '可在下方赤潮记录点击「派查续办」。' : '待值班员提交后在此受理。' }}</p>

    <!-- 现场受理弹窗：必须填写实际接手人，海域默认派查单海域并再次核对 -->
    <div v-if="acceptTarget" class="modal-backdrop" data-testid="accept-modal">
      <form class="modal" @submit.prevent="confirmAccept">
        <h3>受理派查单 {{ acceptTarget.dispatch_no }}</h3>
        <p class="modal-hint">
          仅相同海域（{{ acceptTarget.sea_area }}）可接手；受理后生成排查记录与现场回执，
          实际接手人将长期留存。
        </p>
        <label class="create-field">
          <span>实际接手人</span>
          <input v-model="acceptBy" data-testid="accept-by" required placeholder="请输入现场排查人员姓名" />
        </label>
        <label class="create-field">
          <span>受理海域（核对）</span>
          <input v-model="acceptSeaArea" data-testid="accept-sea" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="acceptTarget = null">取消</button>
          <button class="btn primary" data-testid="accept-confirm" type="submit" :disabled="accepting">
            {{ accepting ? '受理中…' : '确认接手' }}
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  acceptDispatch,
  closeDispatchBatch,
  listDispatch,
  submitDispatch,
  type DispatchOrder,
} from '@/api/dispatch'
import { usePendingDispatch } from '@/composables/usePendingDispatch'

const props = defineProps<{ mode: 'red-tide' | 'field' }>()

const orders = ref<DispatchOrder[]>([])
const errorMessage = ref('')
const infoMessage = ref('')
const acceptTarget = ref<DispatchOrder | null>(null)
const acceptBy = ref('')
const acceptSeaArea = ref('')
const accepting = ref(false)

const { pendingItems, savePending, removePending } = usePendingDispatch()

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listDispatch()
    orders.value = payload.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '派查单读取失败'
  }
}

/** 值班台：从赤潮记录行发起；网络失败时本地暂存，供重联网后重试。 */
async function dispatchFromEvent(red_tide_id: number, sea_area: string, submitted_by: string) {
  errorMessage.value = ''
  infoMessage.value = ''
  try {
    const result = await submitDispatch(red_tide_id, submitted_by)
    if (!result.ok) throw new Error(result.message)
    removePending(red_tide_id)
    infoMessage.value = result.message
    await reload()
    return result
  } catch (error) {
    savePending({ red_tide_id, sea_area, submitted_by })
    errorMessage.value = `${
      error instanceof Error ? error.message : '派查请求未送达'
    }；已本地暂存，重联网后可在上方重试恢复。`
    return null
  }
}

async function retryPending(item: { red_tide_id: number; sea_area: string; submitted_by: string }) {
  const result = await dispatchFromEvent(item.red_tide_id, item.sea_area, item.submitted_by)
  if (result?.ok) infoMessage.value = `已恢复派查单 ${result.order?.dispatch_no ?? ''}，编号未变化。`
}

function openAccept(order: DispatchOrder) {
  acceptTarget.value = order
  acceptBy.value = ''
  acceptSeaArea.value = order.sea_area
  errorMessage.value = ''
}

async function confirmAccept() {
  if (!acceptTarget.value) return
  accepting.value = true
  errorMessage.value = ''
  try {
    const result = await acceptDispatch(
      acceptTarget.value.dispatch_no,
      acceptBy.value.trim(),
      acceptSeaArea.value.trim(),
    )
    if (!result.ok) throw new Error(result.message)
    infoMessage.value = result.message
    acceptTarget.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '受理失败'
  } finally {
    accepting.value = false
  }
}

async function closeBatch(order: DispatchOrder) {
  if (!order.pollution_id) return
  errorMessage.value = ''
  try {
    const result = await closeDispatchBatch(order.pollution_id)
    if (!result.ok) throw new Error(result.message)
    infoMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '批次关闭失败'
  }
}

defineExpose({ dispatchFromEvent, reload })

onMounted(reload)
</script>
