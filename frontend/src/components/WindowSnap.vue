<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import HudIcon, { stripEmoji } from './HudIcon.vue'
import type {
  CompanionMemoryItem,
  CustomTriggerItem,
  DailyChronicleItem,
  MemoryCapsuleItem,
  SnapshotViewItem,
  TimelineEventItem,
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
  timelineEvents: TimelineEventItem[]
  customTriggers: CustomTriggerItem[]
  scenarios: Record<string, string>
  currentScenario: string
  forcedTier: string | null
}>()

const emit = defineEmits<{
  (e: 'snapAsk', slots?: string[]): void
  (e: 'refreshMemory'): void
}>()

const activeDrawer = ref<'none' | 'journal' | 'sim'>('none')
const journalTab = ref<'timeline' | 'capsules' | 'triggers' | 'chronicles'>('timeline')
const selectedSpeed = ref(10)
const exportNote = ref('')
const simStatusNote = ref('')
const scoutLoading = ref<string>('')

// 行内零弹窗胶囊编辑与二次点击删除状态
const editingCapId = ref<number | null>(null)
const pendingDeleteCapId = ref<number | null>(null)
const pendingDeleteEvId = ref<number | null>(null)
const editDraft = reactive({
  nearest_milestone: '',
  user_raw_text: '',
  tags: '',
})

const quickTriggerText = ref('')
const quickTriggerMinutes = ref(20)

const latestCapsule = computed(() => props.capsules[0] || null)
const latestTimeline = computed(() => props.timelineEvents[0] || null)

const latestEventIcon = computed(() => {
  const t = latestTimeline.value?.event_type
  if (t === 'journal_snap') return 'camera' as const
  if (t === 'maneuver_highlight') return 'zap' as const
  if (t === 'route_change') return 'waypoint' as const
  return 'message' as const
})

function toggleDrawer(which: 'journal' | 'sim') {
  activeDrawer.value = activeDrawer.value === which ? 'none' : which
  if (activeDrawer.value === 'journal') {
    emit('refreshMemory')
  }
}

function downloadJournalZip() {
  exportNote.value = '正在打包图文手账+时间轴+GPX...'
  const link = document.createElement('a')
  link.href = '/api/journal/download_zip'
  link.setAttribute('download', `roadtrip_journal_day${props.tripDay}.zip`)
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  setTimeout(() => {
    exportNote.value = '📦 已开始下载 .zip 轨迹手账包'
    setTimeout(() => (exportNote.value = ''), 3500)
  }, 400)
}

function beginEditCapsule(cap: MemoryCapsuleItem) {
  editingCapId.value = cap.id
  pendingDeleteCapId.value = null
  editDraft.nearest_milestone = cap.nearest_milestone || ''
  editDraft.user_raw_text = cap.user_raw_text || cap.ai_reflection || ''
  editDraft.tags = cap.tags || ''
}

async function saveEditCapsule(capId: number) {
  try {
    const res = await fetch(`/api/capsules/${capId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        nearest_milestone: editDraft.nearest_milestone,
        user_raw_text: editDraft.user_raw_text,
        tags: editDraft.tags,
      }),
    })
    const data = await res.json()
    if (data.ok) {
      editingCapId.value = null
      emit('refreshMemory')
    }
  } catch {}
}

async function confirmDeleteCapsule(capId: number) {
  try {
    await fetch(`/api/capsules/${capId}`, { method: 'DELETE' })
    pendingDeleteCapId.value = null
    emit('refreshMemory')
  } catch {}
}

async function confirmDeleteTimelineEvent(evId: number) {
  try {
    await fetch(`/api/timeline/${evId}`, { method: 'DELETE' })
    pendingDeleteEvId.value = null
    emit('refreshMemory')
  } catch {}
}

async function addQuickReminder() {
  const msg = quickTriggerText.value.trim() || '休息活动喝口水'
  try {
    const res = await fetch('/api/triggers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        trigger_kind: 'delay_minutes',
        delay_minutes: Number(quickTriggerMinutes.value || 15),
        remind_message: msg,
      }),
    })
    const data = await res.json()
    if (data.ok) {
      quickTriggerText.value = ''
      emit('refreshMemory')
    }
  } catch {}
}

async function removeTrigger(tid: number) {
  try {
    await fetch(`/api/triggers/${tid}`, { method: 'DELETE' })
    emit('refreshMemory')
  } catch {}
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
    exportNote.value = data.ok ? '已导出 .md 至 data/trips/journals/' : '导出完成'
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

async function triggerVisionScoutDemo(kind: 'slow_car' | 'overtake' | 'hard_brake' | 'scenic_discover') {
  scoutLoading.value = kind
  simStatusNote.value = '👁️ 正在调视觉观察哨看图研判...'
  try {
    const res = await fetch('/api/scout/demo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind }),
    })
    const data = await res.json()
    const latMs = data.scout?._scout_latency_ms
    const mdl = data.scout?._scout_model || 'scout'
    simStatusNote.value = latMs ? `✅ ${mdl} 看图完成 (${latMs}ms)` : `✅ 已触发 ${data.event || kind}`
    emit('refreshMemory')
  } catch {
    simStatusNote.value = '观察哨请求完成'
  } finally {
    scoutLoading.value = ''
    setTimeout(() => (simStatusNote.value = ''), 4200)
  }
}

function formatHHMM(ts: string): string {
  if (!ts) return '--:--'
  return ts.length >= 16 ? ts.slice(11, 16) : ts
}
</script>

<template>
  <div class="bottom-card">
    <div class="snap-row">
      <div class="snap-preview" @click="emit('snapAsk', ['front'])" title="点击抓拍车窗画面">
        <img v-if="snapshot" :src="snapshot.data_url" alt="车窗画面" class="snap-img" />
        <div v-else class="snap-placeholder">
          <HudIcon name="camera" :size="18" />
          <span>待命</span>
        </div>
      </div>

      <div class="snap-info" title="点击展开今日时间轴、手账胶囊、条件提醒与打包下载" @click="toggleDrawer('journal')">
        <div class="meta-headline">
          <template v-if="latestTimeline">
            <span class="hl-time tabular-nums">{{ formatHHMM(latestTimeline.event_time) }}</span>
            <HudIcon :name="latestEventIcon" :size="14" class="hl-icon" />
            <span class="hl-text">{{ stripEmoji(latestTimeline.title) }}</span>
          </template>
          <template v-else-if="latestCapsule">
            <HudIcon name="book" :size="14" class="hl-icon" />
            <span class="hl-text">{{ latestCapsule.nearest_milestone }} · 已记手账</span>
          </template>
          <template v-else>
            <HudIcon name="book" :size="14" class="hl-icon" />
            <span class="hl-text">旅途手账就绪</span>
          </template>
        </div>
        <div class="meta-sub tabular-nums">
          <span>{{ capsules.length }} 手账 · {{ timelineEvents.length }} 动态</span>
          <span v-if="customTriggers.length > 0" class="tr-count">
            <HudIcon name="clock" :size="12" />
            <span>{{ customTriggers.length }} 提醒</span>
          </span>
          <span class="tap-hint">
            <span>{{ activeDrawer === 'journal' ? '收起' : '展开' }}</span>
            <HudIcon :name="activeDrawer === 'journal' ? 'chevron-up' : 'chevron-down'" :size="12" />
          </span>
        </div>
      </div>

      <div class="btn-group">
        <button class="action-btn primary" @click="emit('snapAsk', ['front'])">
          <HudIcon name="camera" :size="17" />
          <span>拍窗外</span>
        </button>
        <button
          class="action-btn subtle"
          :class="{ active: activeDrawer === 'sim' }"
          title="桌面仿真路线、弱网与超车/跟车视觉观察哨联调台"
          @click="toggleDrawer('sim')"
        >
          <HudIcon name="sliders" :size="15" />
          <span>仿真</span>
        </button>
      </div>
    </div>

    <!-- ==================== 时间轴 · 手账胶囊删改 · 条件提醒 · 跨天编年史抽屉 ==================== -->
    <div v-if="activeDrawer === 'journal'" class="sub-drawer">
      <div class="drawer-head">
        <div class="sub-tabs">
          <button
            class="sub-tab"
            :class="{ active: journalTab === 'timeline' }"
            @click="journalTab = 'timeline'"
          >
            今日时间轴 ({{ timelineEvents.length }})
          </button>
          <button
            class="sub-tab"
            :class="{ active: journalTab === 'capsules' }"
            @click="journalTab = 'capsules'"
          >
            手账胶囊 ({{ capsules.length }})
          </button>
          <button
            class="sub-tab"
            :class="{ active: journalTab === 'triggers' }"
            @click="journalTab = 'triggers'"
          >
            条件提醒 ({{ customTriggers.length }})
          </button>
          <button
            class="sub-tab"
            :class="{ active: journalTab === 'chronicles' }"
            @click="journalTab = 'chronicles'"
          >
            编年史 ({{ chronicles.length }})
          </button>
        </div>

        <div class="drawer-tools">
          <span v-if="exportNote" class="status-inline">{{ stripEmoji(exportNote) }}</span>
          <button class="sim-chip accent" @click="downloadJournalZip">
            <HudIcon name="download" :size="12" />
            <span>下载轨迹包 (.zip)</span>
          </button>
        </div>
      </div>

      <!-- 1. 今日事件时间轴视图 -->
      <template v-if="journalTab === 'timeline'">
        <div v-if="timelineEvents.length === 0" class="empty-tip">
          今日暂无事件锚点（有意义的对话、随手记、动态改道或超车高光将自动记入时间轴，可随时让 AI 回溯）
        </div>
        <div v-for="ev in timelineEvents" :key="ev.id" class="tl-item">
          <img v-if="ev.thumb_data_url" :src="ev.thumb_data_url" alt="事件底片" class="tl-thumb" />
          <div class="tl-body">
            <div class="tl-top">
              <span class="tl-time tabular-nums">{{ formatHHMM(ev.event_time) }}</span>
              <strong class="tl-title">{{ stripEmoji(ev.title) }}</strong>
              <span class="cap-badge">@{{ ev.location_name }} · {{ ev.altitude_m }}m</span>
              <div class="item-ops">
                <button
                  v-if="pendingDeleteEvId !== ev.id"
                  class="mini-op"
                  title="移除该时间轴锚点"
                  @click="pendingDeleteEvId = ev.id"
                >
                  <HudIcon name="trash" :size="11" />
                </button>
                <template v-else>
                  <button class="mini-op danger" @click="confirmDeleteTimelineEvent(ev.id)">确认删</button>
                  <button class="mini-op" @click="pendingDeleteEvId = null">取消</button>
                </template>
              </div>
            </div>
            <div class="tl-sum">{{ ev.summary }}</div>
          </div>
        </div>
      </template>

      <!-- 2. 手账胶囊在线编辑与删除视图 -->
      <template v-else-if="journalTab === 'capsules'">
        <div v-if="capsules.length === 0" class="empty-tip">暂无手账胶囊，说“拍一下窗外，记一句…”即可创建</div>
        <div v-for="cap in capsules" :key="cap.id" class="cap-card">
          <template v-if="editingCapId === cap.id">
            <div class="cap-edit-grid">
              <input v-model.trim="editDraft.nearest_milestone" class="dark-mini-input" placeholder="地标名" />
              <input v-model.trim="editDraft.tags" class="dark-mini-input" placeholder="标签(逗号分隔)" />
              <input
                v-model="editDraft.user_raw_text"
                class="dark-mini-input full"
                placeholder="修改随手记内容…"
              />
            </div>
            <div class="item-ops">
              <button class="mini-op save" @click="saveEditCapsule(cap.id)">保存</button>
              <button class="mini-op" @click="editingCapId = null">取消</button>
            </div>
          </template>

          <template v-else>
            <div class="cap-item">
              <span class="cap-badge">Day{{ cap.trip_day }} · {{ cap.altitude_m }}m</span>
              <strong>{{ cap.nearest_milestone }}：</strong>
              <span class="cap-txt">「{{ cap.user_raw_text || cap.ai_reflection }}」</span>
              <span v-if="cap.tags" class="tag-pill">{{ cap.tags }}</span>
              <div class="item-ops">
                <button class="mini-op" @click="beginEditCapsule(cap)">编辑</button>
                <button
                  v-if="pendingDeleteCapId !== cap.id"
                  class="mini-op"
                  @click="pendingDeleteCapId = cap.id"
                >
                  删除
                </button>
                <template v-else>
                  <button class="mini-op danger" @click="confirmDeleteCapsule(cap.id)">确认删</button>
                  <button class="mini-op" @click="pendingDeleteCapId = null">取消</button>
                </template>
              </div>
            </div>
          </template>
        </div>
      </template>

      <!-- 3. 口头/手动条件触发器视图 -->
      <template v-else-if="journalTab === 'triggers'">
        <div class="trigger-add-row">
          <input
            v-model.number="quickTriggerMinutes"
            type="number"
            min="1"
            max="360"
            class="dark-mini-input num"
          />
          <span class="sim-label">分钟后提醒：</span>
          <input
            v-model="quickTriggerText"
            class="dark-mini-input flex1"
            placeholder="如：服务区休息喝水（亦可直接语音跟AI说：距汉中15公里叫我）"
          />
          <button class="sim-chip accent" @click="addQuickReminder">添加</button>
        </div>
        <div v-if="customTriggers.length === 0" class="empty-tip">
          当前无待触发提醒；可直接对 AI 说“20分钟后叫我”“16:30提醒我找酒店”或“海拔超过4000米提醒我”
        </div>
        <div v-for="tr in customTriggers" :key="tr.id" class="cap-item">
          <span class="cap-badge">{{ tr.label }}</span>
          <span class="cap-txt">{{ tr.remind_message }}</span>
          <div class="item-ops">
            <button class="mini-op danger" @click="removeTrigger(tr.id)">移除</button>
          </div>
        </div>
      </template>

      <!-- 4. 跨天共同编年史与专属梗视图 -->
      <template v-else>
        <div class="drawer-tools">
          <button class="sim-chip" @click="exportMarkdownJournal">落盘 .md 手账至本地目录</button>
        </div>
        <div v-if="chronicles.length === 0" class="empty-tip">首日行程进行中，跨天后将自动生成《Day N 共同经历编年史》</div>
        <div v-for="ch in chronicles" :key="ch.trip_day" class="chron-item">{{ ch.summary_text }}</div>
        <div v-if="companionMemories.length > 0" class="joke-row">
          <span v-for="m in companionMemories" :key="m.mem_key" class="joke-pill">
            Day{{ m.origin_day }} · {{ m.content }}
          </span>
        </div>
      </template>
    </div>

    <!-- ==================== 仿真联调台 (含任务5视觉观察哨跟车/超车/急刹/看景仿真) ==================== -->
    <div v-if="activeDrawer === 'sim'" class="sub-drawer">
      <div class="sim-group">
        <span class="sim-label">视觉观察哨:</span>
        <button
          class="sim-chip scout"
          :disabled="Boolean(scoutLoading)"
          @click="triggerVisionScoutDemo('slow_car')"
        >
          跟慢车吐槽
        </button>
        <button
          class="sim-chip scout"
          :disabled="Boolean(scoutLoading)"
          @click="triggerVisionScoutDemo('overtake')"
        >
          超车双帧夸赞
        </button>
        <button
          class="sim-chip scout"
          :disabled="Boolean(scoutLoading)"
          @click="triggerVisionScoutDemo('hard_brake')"
        >
          急刹看图关怀
        </button>
        <button
          class="sim-chip scout"
          :disabled="Boolean(scoutLoading)"
          @click="triggerVisionScoutDemo('scenic_discover')"
        >
          视觉巡检找话题
        </button>
        <span v-if="simStatusNote" class="status-inline">{{ stripEmoji(simStatusNote) }}</span>
      </div>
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
        <button class="sim-chip accent" @click="advanceNextDay">+1天结算</button>
        <button class="sim-chip accent" @click="triggerProactive('geofence')">测垭口预警</button>
        <button class="sim-chip accent" @click="triggerProactive('night_pass')">测禁夜翻预警</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.bottom-card {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 18px;
  padding: 15px 20px;
  flex: 0.72;
  min-height: 98px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 10px;
}

.snap-row {
  display: flex;
  gap: 16px;
  align-items: center;
}

.snap-preview {
  width: 112px;
  height: 66px;
  border-radius: 12px;
  overflow: hidden;
  background: #060911;
  border: 1px solid var(--border-subtle);
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.snap-preview:hover {
  border-color: rgba(45, 212, 191, 0.45);
}

.snap-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.snap-placeholder {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 700;
  color: var(--text-secondary);
}

.snap-info {
  flex: 1;
  min-width: 0;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.meta-headline {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.hl-time {
  font-size: 13.5px;
  font-weight: 800;
  color: var(--accent-cyan);
  flex-shrink: 0;
}

.hl-icon {
  color: #94a3b8;
}

.hl-text {
  font-size: 16px;
  font-weight: 800;
  color: #f8fafc;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.meta-sub {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 13px;
  color: var(--text-secondary);
}

.tr-count,
.tap-hint {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.tr-count {
  color: #fde68a;
  font-weight: 700;
}

.tap-hint {
  color: #64748b;
  font-size: 12.5px;
}

.btn-group {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
  align-items: center;
}

.action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  background: var(--bg-panel-elevated);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
  border-radius: 13px;
  height: 50px;
  padding: 0 16px;
  font-size: 13.5px;
  font-weight: 700;
  cursor: pointer;
  white-space: nowrap;
}

.action-btn.primary {
  background: rgba(45, 212, 191, 0.16);
  color: #99f6e4;
  border-color: rgba(45, 212, 191, 0.45);
  font-size: 15.5px;
  font-weight: 800;
  padding: 0 20px;
}

.action-btn.primary:hover {
  background: rgba(45, 212, 191, 0.26);
  color: #ffffff;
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
  max-height: 235px;
  overflow-y: auto;
  touch-action: pan-y;
}

.drawer-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sub-tabs {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
}

.sub-tab {
  font-size: 11px;
  font-weight: 700;
  padding: 4px 9px;
  border-radius: 7px;
  background: rgba(15, 23, 42, 0.85);
  color: #94a3b8;
  border: 1px solid rgba(148, 163, 184, 0.2);
  cursor: pointer;
}

.sub-tab.active {
  background: rgba(45, 212, 191, 0.18);
  color: #99f6e4;
  border-color: rgba(45, 212, 191, 0.52);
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

.tl-item {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  background: var(--bg-panel-elevated);
  border-left: 2px solid #2dd4bf;
  padding: 6px 8px;
  border-radius: 7px;
}

.tl-thumb {
  width: 68px;
  height: 40px;
  object-fit: cover;
  border-radius: 5px;
  flex-shrink: 0;
  border: 1px solid rgba(148, 163, 184, 0.25);
}

.tl-body {
  flex: 1;
  min-width: 0;
}

.tl-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.tl-time {
  font-size: 11px;
  font-weight: 700;
  color: #5eead4;
}

.tl-title {
  font-size: 11.5px;
  color: #f1f5f9;
}

.tl-sum {
  font-size: 11px;
  color: #94a3b8;
  margin-top: 2px;
  line-height: 1.38;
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

.cap-card {
  background: var(--bg-panel-elevated);
  padding: 6px 8px;
  border-radius: 7px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.cap-item {
  font-size: 11.5px;
  color: #cbd5e1;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.cap-txt {
  flex: 1;
  min-width: 140px;
}

.tag-pill {
  font-size: 10px;
  color: #a7f3d0;
  background: rgba(16, 185, 129, 0.14);
  padding: 1px 6px;
  border-radius: 5px;
}

.cap-edit-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 5px;
}

.dark-mini-input {
  background: rgba(9, 12, 20, 0.92);
  color: #f1f5f9;
  border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 6px;
  padding: 4px 7px;
  font-size: 11px;
  outline: none;
}

.dark-mini-input.full {
  grid-column: 1 / -1;
}

.dark-mini-input.num {
  width: 56px;
}

.dark-mini-input.flex1 {
  flex: 1;
  min-width: 150px;
}

.trigger-add-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.item-ops {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 4px;
}

.mini-op {
  background: rgba(15, 23, 42, 0.85);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 5px;
  padding: 2px 6px;
  font-size: 10.5px;
  cursor: pointer;
}

.mini-op.save {
  color: #a7f3d0;
  border-color: rgba(52, 211, 153, 0.5);
}

.mini-op.danger {
  color: #fecaca;
  border-color: rgba(248, 113, 113, 0.55);
  background: rgba(185, 28, 28, 0.28);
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

.sim-chip:disabled {
  opacity: 0.55;
  cursor: default;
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

.sim-chip.scout {
  border-color: rgba(45, 212, 191, 0.45);
  color: #99f6e4;
  background: rgba(13, 148, 136, 0.16);
}
</style>
