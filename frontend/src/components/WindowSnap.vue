<script setup lang="ts">
import { computed, ref } from 'vue'
import type {
  CompanionMemoryItem,
  DailyChronicleItem,
  MemoryCapsuleItem,
  SnapshotViewItem,
} from '../composables/useCopilotWs'

const props = defineProps<{
  snapshot: {
    data_url: string
    filename: string
    altitude_m: number
    milestone_name: string
    size_kb: number
    camera_slot?: string
    used_onset_latch?: boolean
    all_views?: SnapshotViewItem[]
  } | null
  tripDay: number
  capsules: MemoryCapsuleItem[]
  chronicles: DailyChronicleItem[]
  companionMemories: CompanionMemoryItem[]
  scenarios: Record<string, string>
  currentScenario: string
  forcedTier: string | null
}>()

const emit = defineEmits<{
  (e: 'snapAsk', slots?: string[]): void
  (e: 'refreshMemory'): void
}>()

const activeDrawer = ref<'none' | 'journal' | 'sim'>('none')
const selectedSpeed = ref(10)
const exportNote = ref('')
const simStatusNote = ref('')

const latestCapsule = computed(() => props.capsules[0] || null)

function toggleDrawer(which: 'journal' | 'sim') {
  activeDrawer.value = activeDrawer.value === which ? 'none' : which
  if (activeDrawer.value === 'journal') {
    emit('refreshMemory')
  }
}

async function switchScenario(key: string, tier: string | null = props.forcedTier, syncDay = false) {
  await fetch('/api/sim/control', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      scenario: key,
      speed_multiplier: selectedSpeed.value,
      forced_network_tier: tier,
      sync_default_day: syncDay,
    }),
  }).catch(() => {})
}

async function advanceNextDay() {
  simStatusNote.value = `正在归纳 Day ${props.tripDay} 编年史...`
  try {
    const res = await fetch('/api/trip/advance_day', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    })
    const data = await res.json()
    if (data.ok) {
      simStatusNote.value = `已进入 Day ${data.new_day}`
      emit('refreshMemory')
    }
  } catch {
    simStatusNote.value = ''
  }
  setTimeout(() => (simStatusNote.value = ''), 3500)
}

async function exportMarkdownJournal() {
  exportNote.value = '正在导出...'
  try {
    const res = await fetch('/api/journal/export', { method: 'POST' })
    const data = await res.json()
    exportNote.value = data.ok ? '已导出至 data/trips/journals/' : '导出完成'
  } catch {
    exportNote.value = ''
  }
  setTimeout(() => (exportNote.value = ''), 4000)
}

async function triggerProactive(kind: string) {
  await fetch('/api/proactive/demo', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind }),
  }).catch(() => {})
}
</script>

<template>
  <div class="bottom-card">
    <div class="snap-row">
      <div class="snap-preview" @click="emit('snapAsk', ['front'])" title="点击抓拍车窗画面">
        <img v-if="snapshot" :src="snapshot.data_url" alt="车窗画面" class="snap-img" />
        <div v-else class="snap-placeholder">📸 车窗待命</div>
      </div>

      <div class="snap-info">
        <div class="meta-title-row">
          <span class="meta-title">旅途手账</span>
          <span class="count-text">{{ capsules.length }} 条记录</span>
        </div>
        <div v-if="latestCapsule" class="meta-quote">
          {{ latestCapsule.nearest_milestone }}:「{{ latestCapsule.user_raw_text || latestCapsule.ai_reflection }}」
        </div>
        <div v-else class="meta-quote">说“拍一下左边雪山，记一句…”自动存下手账</div>
      </div>

      <div class="btn-group">
        <button class="action-btn primary" @click="emit('snapAsk', ['front'])">📸 拍窗外</button>
        <button
          class="action-btn"
          :class="{ active: activeDrawer === 'journal' }"
          @click="toggleDrawer('journal')"
        >
          手账库
        </button>
        <button
          class="action-btn subtle"
          :class="{ active: activeDrawer === 'sim' }"
          title="桌面仿真路线与弱网联调台"
          @click="toggleDrawer('sim')"
        >
          仿真
        </button>
      </div>
    </div>

    <div v-if="activeDrawer === 'journal'" class="sub-drawer">
      <div class="drawer-head">
        <span class="drawer-title">跨天手账与共同记忆 (Day {{ tripDay }})</span>
        <div class="drawer-tools">
          <span v-if="exportNote" class="status-inline">{{ exportNote }}</span>
          <button class="sim-chip accent" @click="exportMarkdownJournal">导出 .md 手账</button>
        </div>
      </div>
      <div v-for="ch in chronicles" :key="ch.trip_day" class="chron-item">{{ ch.summary_text }}</div>
      <div v-if="companionMemories.length > 0" class="joke-row">
        <span v-for="m in companionMemories" :key="m.mem_key" class="joke-pill">
          Day{{ m.origin_day }} · {{ m.content }}
        </span>
      </div>
      <div v-if="capsules.length === 0" class="empty-tip">暂无手账记录</div>
      <div v-for="cap in capsules.slice(0, 5)" :key="cap.id" class="cap-item">
        <span class="cap-badge">Day{{ cap.trip_day }} · {{ cap.altitude_m }}m</span>
        <strong>{{ cap.nearest_milestone }}：</strong>
        <span>「{{ cap.user_raw_text || cap.ai_reflection }}」</span>
      </div>
    </div>

    <div v-if="activeDrawer === 'sim'" class="sub-drawer">
      <div class="sim-group">
        <span class="sim-label">路线仿真:</span>
        <button
          v-for="(title, key) in scenarios"
          :key="key"
          class="sim-chip"
          :class="{ active: currentScenario === key }"
          @click="switchScenario(String(key))"
        >
          {{ title.split(' ')[1] || title.split(' ')[0] }}
        </button>
      </div>
      <div class="sim-group">
        <span class="sim-label">网况/跨天:</span>
        <button class="sim-chip" :class="{ active: forcedTier === null }" @click="switchScenario(currentScenario, null)">自动</button>
        <button class="sim-chip" :class="{ active: forcedTier === 'L1' }" @click="switchScenario(currentScenario, 'L1')">L1</button>
        <button class="sim-chip" :class="{ active: forcedTier === 'L2' }" @click="switchScenario(currentScenario, 'L2')">L2弱网</button>
        <button class="sim-chip" :class="{ active: forcedTier === 'L3' }" @click="switchScenario(currentScenario, 'L3')">L3断网</button>
        <button class="sim-chip accent" @click="advanceNextDay">+1天</button>
        <button class="sim-chip accent" @click="triggerProactive('geofence')">测垭口预警</button>
        <span v-if="simStatusNote" class="status-inline">{{ simStatusNote }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.bottom-card {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  padding: 11px 15px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.snap-row {
  display: flex;
  gap: 12px;
  align-items: center;
}

.snap-preview {
  width: 96px;
  height: 58px;
  border-radius: 10px;
  overflow: hidden;
  background: #060911;
  border: 1px solid var(--border-subtle);
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.snap-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.snap-placeholder {
  font-size: 11px;
  color: var(--text-secondary);
}

.snap-info {
  flex: 1;
  min-width: 0;
}

.meta-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.meta-title {
  font-size: 13.5px;
  font-weight: 700;
  color: #f8fafc;
}

.count-text {
  font-size: 11px;
  color: var(--text-secondary);
}

.meta-quote {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 3px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.btn-group {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}

.action-btn {
  background: var(--bg-panel-elevated);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
  border-radius: 10px;
  padding: 7px 11px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}

.action-btn.primary {
  background: rgba(45, 212, 191, 0.14);
  color: var(--accent-cyan);
  border-color: rgba(45, 212, 191, 0.36);
}

.action-btn.subtle {
  color: var(--text-secondary);
}

.action-btn.active {
  border-color: var(--accent-blue);
  color: #bae6fd;
}

.sub-drawer {
  border-top: 1px solid var(--border-subtle);
  padding-top: 9px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  max-height: 180px;
  overflow-y: auto;
  touch-action: pan-y;
}

.drawer-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.drawer-title {
  font-size: 12px;
  font-weight: 700;
  color: var(--accent-cyan);
}

.drawer-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.status-inline {
  font-size: 11px;
  color: #6ee7b7;
}

.chron-item {
  font-size: 11.5px;
  color: #fde68a;
  background: rgba(251, 191, 36, 0.08);
  border-left: 2px solid var(--accent-amber);
  padding: 5px 8px;
  border-radius: 6px;
}

.joke-row {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.joke-pill {
  font-size: 11px;
  background: rgba(45, 212, 191, 0.12);
  color: #99f6e4;
  padding: 2px 8px;
  border-radius: 6px;
}

.cap-item {
  font-size: 11.5px;
  color: #cbd5e1;
  background: var(--bg-panel-elevated);
  padding: 5px 8px;
  border-radius: 7px;
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.cap-badge {
  font-size: 10.5px;
  color: var(--accent-blue);
  background: rgba(56, 189, 248, 0.14);
  padding: 1px 6px;
  border-radius: 5px;
}

.empty-tip {
  font-size: 11.5px;
  color: var(--text-secondary);
}

.sim-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.sim-label {
  font-size: 11.5px;
  color: var(--text-secondary);
}

.sim-chip {
  font-size: 11.5px;
  padding: 4px 9px;
  border-radius: 7px;
  background: var(--bg-panel-elevated);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
  cursor: pointer;
}

.sim-chip.active {
  background: #0d9488;
  color: #ffffff;
  border-color: #14b8a6;
}

.sim-chip.accent {
  border-color: rgba(251, 191, 36, 0.4);
  color: #fde68a;
}
</style>
