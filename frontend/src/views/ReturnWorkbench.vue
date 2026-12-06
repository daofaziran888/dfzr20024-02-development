<template>
  <section class="page return-page">
    <header class="page-head">
      <div>
        <h2>归还工作台</h2>
        <p class="page-desc">
          馆员签收实际归还册数与保存情况并取得上架交接单；库房按交接单签收实际架位。
          归还验收与完成上架是两个事实，未上架实物不计入可借册数。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" @click="reload">刷新数据</button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">待库房办理交接单</span>
        <strong class="stat-value">{{ workbench.open_handover_count }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">累计归还回执</span>
        <strong class="stat-value">{{ workbench.receipt_count }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">调阅单总数</span>
        <strong class="stat-value">{{ workbench.items.length }}</strong>
      </article>
    </div>

    <nav class="tab-bar" role="tablist">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        class="tab-btn"
        :class="{ active: activeTab === tab.key }"
        type="button"
        role="tab"
        :aria-selected="activeTab === tab.key"
        @click="activeTab = tab.key"
      >
        {{ tab.label }}
      </button>
    </nav>

    <p v-if="message" class="notice" :class="messageKind" role="status">{{ message }}</p>

    <!-- ============ 馆员：归还签收 ============ -->
    <div v-if="activeTab === 'receive'" class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>调阅单</th><th>古籍编号</th><th>调阅人</th><th>借出册数</th>
            <th>实归册数（已验收）</th><th>待上架册数</th><th>在外未归</th><th>归还状态</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in workbench.items" :key="item.调阅单id">
            <td>#{{ item.调阅单id }}</td>
            <td>{{ item.古籍编号 }}</td>
            <td>{{ item.调阅人 }}</td>
            <td>{{ item.借出册数 }}</td>
            <td><strong>{{ item.已归册数 }}</strong></td>
            <td><span :class="{ warn: item.待上架册数 > 0 }">{{ item.待上架册数 }}</span></td>
            <td>{{ item.在外未归册数 }}</td>
            <td>
              <span class="state-pill" :data-state="item.归还状态">{{ item.归还状态 }}</span>
            </td>
            <td class="row-actions">
              <button
                class="link"
                type="button"
                :disabled="item.在外未归册数 <= 0"
                :data-testid="`open-receive-${item.调阅单id}`"
                @click="openReceive(item)"
              >
                签收归还
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 签收弹窗 -->
    <div v-if="receiveTarget" class="modal-backdrop" data-testid="receive-modal">
      <form class="modal" @submit.prevent="submitReceive">
        <h3>归还签收 · 调阅单 #{{ receiveTarget.调阅单id }}</h3>
        <p class="modal-sub">
          {{ receiveTarget.古籍编号 }} ｜ 借出 {{ receiveTarget.借出册数 }} 册，
          已归 {{ receiveTarget.已归册数 }} 册，在外未归 {{ receiveTarget.在外未归册数 }} 册
        </p>
        <label class="create-field">
          <span>本次实归册数（1-{{ receiveTarget.在外未归册数 }}）</span>
          <input v-model.number="receiveForm.returned_count" type="number" min="1"
                 :max="receiveTarget.在外未归册数" required data-testid="receive-count" />
        </label>
        <label class="create-field">
          <span>保存情况</span>
          <input v-model="receiveForm.condition" required placeholder="如：封面磨损、内页完好"
                 data-testid="receive-condition" />
        </label>
        <label class="create-field">
          <span>签收馆员</span>
          <input v-model="receiveForm.librarian" placeholder="归还台馆员" data-testid="receive-librarian" />
        </label>
        <p class="modal-hint">提交后生成不可回退的归还回执，并自动开具一张上架交接单。</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="receiveTarget = null">取消</button>
          <button class="btn primary" type="submit" :disabled="submitting" data-testid="submit-receive">
            {{ submitting ? '提交中…' : '确认签收' }}
          </button>
        </div>
      </form>
    </div>

    <!-- ============ 库房：上架交接 ============ -->
    <template v-if="activeTab === 'handover'">
      <form class="filter-bar" @submit.prevent>
        <label class="filter-item">
          <span>按状态筛选</span>
          <select v-model="handoverStatus" @change="reloadHandovers">
            <option value="">全部</option>
            <option value="待库房领取">待库房领取</option>
            <option value="已领取">已领取</option>
            <option value="已暂存">已暂存</option>
            <option value="已上架">已上架</option>
          </select>
        </label>
      </form>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>交接单</th><th>来源调阅单</th><th>古籍编号</th><th>册数</th>
              <th>状态</th><th>目标架位</th><th>实际架位</th><th>暂存位</th><th>领取人</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="h in handovers" :key="h.id">
              <td>H-{{ String(h.id).padStart(4, '0') }}</td>
              <td>#{{ h.来源调阅单id }}</td>
              <td>{{ h.古籍编号 }}</td>
              <td>{{ h.册数 }}</td>
              <td><span class="state-pill" :data-state="h.状态">{{ h.状态 }}</span></td>
              <td>{{ formatLocation(h.目标库房位置) }}</td>
              <td>{{ h.实际上架位置 ? formatLocation(h.实际上架位置) : '—' }}</td>
              <td>{{ h.暂存位置 ? formatLocation(h.暂存位置) : '—' }}</td>
              <td>{{ h.领取人 || '—' }}</td>
              <td class="row-actions">
                <button v-if="h.状态 === '待库房领取'" class="link" type="button"
                        :data-testid="`claim-${h.id}`" @click="onClaim(h)">领取</button>
                <template v-if="['已领取', '已暂存'].includes(h.状态)">
                  <button class="link" type="button" :data-testid="`shelve-${h.id}`"
                          @click="onShelve(h)">签收上架</button>
                  <button class="link" type="button" @click="openReassign(h)">改配架位</button>
                  <button class="link" type="button" @click="openTempHolding(h)">登记暂存</button>
                  <button class="link" type="button" @click="onCheckConflicts(h)">核对冲突</button>
                </template>
                <span v-if="h.状态 === '已上架'" class="muted-text">已完成</span>
              </td>
            </tr>
            <tr v-if="!handovers.length">
              <td colspan="10" class="empty-state">暂无交接单</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- 改配架位弹窗 -->
    <div v-if="reassignTarget" class="modal-backdrop">
      <form class="modal" @submit.prevent="submitReassign">
        <h3>改配架位 · H-{{ String(reassignTarget.id).padStart(4, '0') }}</h3>
        <p class="modal-sub">当前目标：{{ formatLocation(reassignTarget.目标库房位置) }}</p>
        <label class="create-field">
          <span>选择正式架位（临时交接位不可选）</span>
          <select v-model="reassignForm.location_id" required>
            <option value="" disabled>请选择架位</option>
            <option v-for="loc in formalLocations" :key="Number(loc.id)" :value="Number(loc.id)">
              {{ loc.库房编号 }} - {{ loc.架号 }} - {{ loc.层号 }}
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>经办人</span>
          <input v-model="reassignForm.keeper" placeholder="库房经办人" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="reassignTarget = null">取消</button>
          <button class="btn primary" type="submit" :disabled="submitting">确认改配</button>
        </div>
      </form>
    </div>

    <!-- 临时暂存弹窗 -->
    <div v-if="holdingTarget" class="modal-backdrop">
      <form class="modal" @submit.prevent="submitTempHolding">
        <h3>登记临时暂存 · H-{{ String(holdingTarget.id).padStart(4, '0') }}</h3>
        <p class="modal-sub">暂存不等于上架，实物仍计入待上架册数。</p>
        <label class="create-field">
          <span>选择临时交接位</span>
          <select v-model="holdingForm.location_id" required>
            <option value="" disabled>请选择临时交接位</option>
            <option v-for="loc in tempLocations" :key="Number(loc.id)" :value="Number(loc.id)">
              {{ loc.库房编号 }} - {{ loc.架号 }} - {{ loc.层号 }}
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>经办人</span>
          <input v-model="holdingForm.keeper" placeholder="库房经办人" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="holdingTarget = null">取消</button>
          <button class="btn primary" type="submit" :disabled="submitting">确认暂存</button>
        </div>
      </form>
    </div>

    <!-- ============ 可借册数 ============ -->
    <div v-if="activeTab === 'availability'" class="table-scroll">
      <table class="data-table">
        <thead>
          <tr><th>馆藏编号</th><th>书名</th><th>总册数</th><th>在借册数</th><th>待上架册数</th><th>可借册数</th></tr>
        </thead>
        <tbody>
          <tr v-for="row in availability" :key="row.馆藏编号">
            <td>{{ row.馆藏编号 }}</td>
            <td>{{ row.书名 }}</td>
            <td>{{ row.总册数 }}</td>
            <td>{{ row.在借册数 }}</td>
            <td><span :class="{ warn: row.待上架册数 > 0 }">{{ row.待上架册数 }}</span></td>
            <td><strong>{{ row.可借册数 }}</strong></td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  checkConflicts,
  claimHandover,
  loadAvailability,
  loadHandovers,
  loadStorage,
  loadWorkbench,
  receiveReturn,
  reassignHandover,
  shelveHandover,
  tempHolding,
} from '@/api/return-service'
import type {
  AvailabilityRow,
  HandoverRow,
  StoreLocation,
  WorkbenchItem,
  WorkbenchResult,
} from '@/api/return-service'

const tabs = [
  { key: 'receive', label: '归还签收（馆员）' },
  { key: 'handover', label: '上架交接（库房）' },
  { key: 'availability', label: '可借册数' },
] as const

const activeTab = ref<(typeof tabs)[number]['key']>('receive')
const workbench = ref<WorkbenchResult>({ items: [], open_handover_count: 0, receipt_count: 0 })
const handovers = ref<HandoverRow[]>([])
const availability = ref<AvailabilityRow[]>([])
const storage = ref<Record<string, unknown>[]>([])
const handoverStatus = ref('')
const message = ref('')
const messageKind = ref<'ok' | 'err'>('ok')
const submitting = ref(false)

const receiveTarget = ref<WorkbenchItem | null>(null)
const receiveForm = ref({ returned_count: 1, condition: '', librarian: '' })
const reassignTarget = ref<HandoverRow | null>(null)
const reassignForm = ref({ location_id: '', keeper: '' })
const holdingTarget = ref<HandoverRow | null>(null)
const holdingForm = ref({ location_id: '', keeper: '' })

const formalLocations = computed(() => storage.value.filter((loc) => !loc.临时交接位))
const tempLocations = computed(() => storage.value.filter((loc) => loc.临时交接位))

function formatLocation(loc: StoreLocation | null): string {
  if (!loc) return '—'
  return `${loc.库房编号} ${loc.架号} / ${loc.层号}层`
}

function notify(text: string, ok = true) {
  message.value = text
  messageKind.value = ok ? 'ok' : 'err'
}

async function reload() {
  try {
    const [wb, av, locs] = await Promise.all([loadWorkbench(), loadAvailability(), loadStorage()])
    workbench.value = wb
    availability.value = av
    storage.value = locs
    if (activeTab.value === 'handover') await reloadHandovers()
  } catch (error) {
    notify(error instanceof Error ? error.message : '数据加载失败', false)
  }
}

async function reloadHandovers() {
  try {
    handovers.value = await loadHandovers(handoverStatus.value || undefined)
  } catch (error) {
    notify(error instanceof Error ? error.message : '交接单加载失败', false)
  }
}

function openReceive(item: WorkbenchItem) {
  receiveTarget.value = item
  receiveForm.value = { returned_count: 1, condition: '', librarian: '' }
  message.value = ''
}

async function submitReceive() {
  if (!receiveTarget.value) return
  submitting.value = true
  try {
    // 幂等令牌：响应中断后用同一张调阅单重试时复用，避免册数与待办翻倍
    const token = `wb-${receiveTarget.value.调阅单id}-${Date.now()}-${Math.round(
      receiveForm.value.returned_count,
    )}`
    const result = await receiveReturn({
      lend_id: receiveTarget.value.调阅单id,
      returned_count: Number(receiveForm.value.returned_count),
      condition: receiveForm.value.condition,
      librarian: receiveForm.value.librarian,
      client_token: token,
    })
    if (!result.ok) {
      notify(result.message, false)
      return
    }
    notify(result.message || '归还签收成功')
    receiveTarget.value = null
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '签收失败', false)
  } finally {
    submitting.value = false
  }
}

async function onClaim(h: HandoverRow) {
  const keeper = window.prompt('请输入领取的库房经办人', '库房经办人')
  if (keeper === null) return
  const result = await claimHandover(h.id, keeper)
  notify(result.message, result.ok)
  if (result.ok) await reloadHandovers()
}

async function onShelve(h: HandoverRow) {
  const keeper = window.prompt('请输入签收实际架位的库房管理员', h.领取人 || '库房管理员')
  if (keeper === null) return
  const result = await shelveHandover(h.id, keeper)
  notify(result.message, result.ok)
  if (result.ok) await reload()
}

function openReassign(h: HandoverRow) {
  reassignTarget.value = h
  reassignForm.value = { location_id: '', keeper: h.领取人 || '' }
}

async function submitReassign() {
  if (!reassignTarget.value || !reassignForm.value.location_id) return
  submitting.value = true
  try {
    const result = await reassignHandover(
      reassignTarget.value.id,
      Number(reassignForm.value.location_id),
      reassignForm.value.keeper,
    )
    notify(result.message, result.ok)
    if (result.ok) {
      reassignTarget.value = null
      await reloadHandovers()
    }
  } finally {
    submitting.value = false
  }
}

function openTempHolding(h: HandoverRow) {
  holdingTarget.value = h
  holdingForm.value = { location_id: '', keeper: h.领取人 || '' }
}

async function submitTempHolding() {
  if (!holdingTarget.value || !holdingForm.value.location_id) return
  submitting.value = true
  try {
    const result = await tempHolding(
      holdingTarget.value.id,
      Number(holdingForm.value.location_id),
      holdingForm.value.keeper,
    )
    notify(result.message, result.ok)
    if (result.ok) {
      holdingTarget.value = null
      await reloadHandovers()
    }
  } finally {
    submitting.value = false
  }
}

async function onCheckConflicts(h: HandoverRow) {
  try {
    const result = await checkConflicts(h.id)
    notify(result.message, result.can_continue)
  } catch (error) {
    notify(error instanceof Error ? error.message : '冲突核对失败', false)
  }
}

onMounted(reload)
</script>

<style scoped>
.tab-bar { display: flex; gap: 8px; margin: 14px 0; }
.tab-btn {
  border: 1px solid var(--border); background: #fff; border-radius: 8px;
  padding: 8px 16px; cursor: pointer; font: inherit;
}
.tab-btn.active { background: var(--brand); color: #fff; border-color: var(--brand); }
.notice { padding: 10px 14px; border-radius: 8px; font-size: 13px; }
.notice.ok { background: #e7f4ec; color: #1d6f3c; border: 1px solid #b7dfc4; }
.notice.err { background: #fdecea; color: #b42318; border: 1px solid #f3c2bd; }
.state-pill {
  display: inline-block; padding: 2px 10px; border-radius: 999px;
  font-size: 12px; background: #eef2f0; color: #344e40; white-space: nowrap;
}
.state-pill[data-state='已验收'], .state-pill[data-state='已上架'] { background: #dff0e5; color: #1d6f3c; }
.state-pill[data-state='部分归还'], .state-pill[data-state='已领取'], .state-pill[data-state='已暂存'] {
  background: #fdf0da; color: #9a6207;
}
.state-pill[data-state='待库房领取'] { background: #e6eefc; color: #1f5fb3; }
.warn { color: #b42318; font-weight: 700; }
.muted-text { color: var(--muted); font-size: 12px; }
.modal-sub { color: var(--muted); font-size: 13px; margin: 4px 0 12px; }
.modal-hint { color: var(--muted); font-size: 12px; }
.filter-item select { padding: 8px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; }
.create-field select { width: 100%; padding: 8px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; }
</style>
