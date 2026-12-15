<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import Live2dAvatarCanvas, {
  AVATAR_PRESETS,
  type AvatarModelId,
  type AvatarPreset,
  type VoiceChoiceId,
} from './Live2dAvatarCanvas.vue'
import MossCoreStage from './MossCoreStage.vue'
import type { MouthVowels, PersonalityId, RecallBadgeItem } from '../composables/useCopilotWs'
import { useHandsFreeVad, type VoiceprintInfo } from '../composables/useHandsFreeVad'

type VoicePresetId = VoiceChoiceId

const props = defineProps<{
  avatarModelId: string
  personalityPreset: PersonalityId
  emotion: 'happy' | 'excited' | 'care' | 'warn' | 'thinking' | 'calm'
  status: 'idle' | 'listening' | 'thinking' | 'speaking'
  aiSpeakingOrTail?: boolean
  personaStance: 'chill_banter' | 'shared_awe' | 'focused_buddy'
  tripDay: number
  mouthOpen: number
  mouthVowels: MouthVowels
  voicePreset: VoicePresetId
  autoMossHazard: boolean
  mossTakeoverActive: boolean
  pendingGesture: { kind: 'greeting' | 'special'; seq: number } | null
  toolActionBadge: string
  subtitle: string
  userTranscript: string
  recallBadge: RecallBadgeItem | null
  voiceprint?: VoiceprintInfo
}>()

const emit = defineEmits<{
  (e: 'send', text: string, capturePhoto?: boolean, cameraSlots?: string[]): void
  (e: 'interrupt'): void
  (e: 'speechOnset'): void
  (e: 'softDuck', ducked: boolean): void
}>()

const VALID_IDS = AVATAR_PRESETS.map((p) => p.id)
const rawSaved =
  props.avatarModelId ||
  (typeof localStorage !== 'undefined' && localStorage.getItem('tibet_copilot_live2d')) ||
  'hiyori'
const activeAvatarId = ref<AvatarModelId>(
  VALID_IDS.includes(rawSaved as AvatarModelId) ? (rawSaved as AvatarModelId) : 'hiyori',
)

// 统一收敛为单一清爽的「形象与声音」抽屉 + 可选「快捷指令」微菜单，彻底告别满屏按钮
const activePopover = ref<'none' | 'studio' | 'prompts'>('none')
const drawerFilter = ref<'all' | 'male' | 'female' | 'special'>('all')

const filteredPresets = computed(() => {
  if (drawerFilter.value === 'all') return AVATAR_PRESETS
  return AVATAR_PRESETS.filter((p) => p.category === drawerFilter.value)
})

const PERSONALITY_ORDER: Array<{ id: PersonalityId; short: string }> = [
  { id: 'lively_cute', short: '元气灵动' },
  { id: 'gentle_healing', short: '温柔治愈' },
  { id: 'witty_roast', short: '搞笑损友' },
  { id: 'calm_veteran', short: '沉稳博学' },
  { id: 'moss_scifi', short: '🔴 MOSS科幻' },
]

const VOICE_ORDER: Array<{ id: VoicePresetId; short: string }> = [
  { id: 'xiaoyi', short: '元气晓伊(女)' },
  { id: 'xiaoxiao', short: '温柔晓晓(女)' },
  { id: 'xiaoni', short: '陕味晓妮(女)' },
  { id: 'yunxi', short: '阳光云希(男)' },
  { id: 'yunjian', short: '沉稳云健(男)' },
  { id: 'moss', short: '🔴 MOSS科幻' },
]

const localVoiceId = ref<VoicePresetId>(props.voicePreset || 'xiaoyi')
const localPersonalityId = ref<PersonalityId>(props.personalityPreset || 'lively_cute')
const localAutoMoss = ref<boolean>(props.autoMossHazard)

watch(
  () => props.avatarModelId,
  (aid) => {
    if (aid && VALID_IDS.includes(aid as AvatarModelId)) {
      activeAvatarId.value = aid as AvatarModelId
    }
  },
)
watch(
  () => props.personalityPreset,
  (p) => {
    if (p) localPersonalityId.value = p
  },
)
watch(
  () => props.voicePreset,
  (v) => {
    if (v) localVoiceId.value = v
  },
)
watch(
  () => props.autoMossHazard,
  (v) => {
    localAutoMoss.value = v
  },
)
watch(
  () => props.pendingGesture?.seq,
  () => {
    if (props.pendingGesture && activeAvatarId.value !== 'moss_core') {
      live2dStageRef.value?.playGesture(props.pendingGesture.kind)
    }
  },
)

const live2dStageRef = ref<InstanceType<typeof Live2dAvatarCanvas> | null>(null)
const customInput = ref('')

const {
  handsFreeActive,
  manualRecording,
  isUserSpeaking,
  isTranscribing,
  isEnrollingVoiceprint,
  micVolume,
  micStatusNote,
  audioInputs,
  selectedMicDeviceId,
  refreshAudioDevices,
  selectMicDevice,
  toggleHandsFree,
  toggleManualRecording,
  enrollDriverVoiceprint,
} = useHandsFreeVad({
  onSpeechOnset: () => emit('speechOnset'),
  onBargeIn: () => emit('interrupt'),
  onSoftDuck: (ducked) => emit('softDuck', ducked),
  isAiSpeaking: () => Boolean(props.aiSpeakingOrTail || props.status === 'speaking'),
  isAiThinking: () => props.status === 'thinking',
  isVoiceprintLockActive: () => Boolean(props.voiceprint?.enrolled && props.voiceprint?.enabled),
  onFallbackDemo: () => {
    emit('speechOnset')
    emit('send', '拍一下左边雪山，记一句：今天折多山这日照金山太绝了！', true, ['left'])
  },
})

async function toggleVoiceprintLock() {
  if (!props.voiceprint?.enrolled) return
  try {
    await fetch('/api/audio/voiceprint/toggle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: !props.voiceprint.enabled }),
    })
  } catch {}
}

async function resetVoiceprint() {
  try {
    await fetch('/api/audio/voiceprint', { method: 'DELETE' })
  } catch {}
}

const currentPreset = computed<AvatarPreset>(
  () => AVATAR_PRESETS.find((p) => p.id === activeAvatarId.value) || AVATAR_PRESETS[0],
)

const isMossVisualOrVoice = computed(
  () => activeAvatarId.value === 'moss_core' || localVoiceId.value === 'moss' || props.mossTakeoverActive,
)

const effectiveStatus = computed<'idle' | 'listening' | 'thinking' | 'speaking'>(() => {
  if (isUserSpeaking.value || manualRecording.value) return 'listening'
  if (isTranscribing.value) return 'thinking'
  return props.status
})

const auraColor = computed(() => {
  if (isMossVisualOrVoice.value) return '#ef4444'
  if (props.emotion === 'warn') return '#f87171'
  if (props.emotion === 'excited') return '#fbbf24'
  if (props.emotion === 'care') return '#38bdf8'
  if (effectiveStatus.value === 'listening' || handsFreeActive.value) return '#34d399'
  return '#2dd4bf'
})

const reactiveEnergy = computed(() => {
  if (effectiveStatus.value === 'speaking') return props.mouthOpen
  if (effectiveStatus.value === 'listening' || handsFreeActive.value) return micVolume.value
  return 0.06
})

const currentVoiceMeta = computed(
  () => VOICE_ORDER.find((v) => v.id === localVoiceId.value) || VOICE_ORDER[0],
)

const currentPersonalityMeta = computed(
  () => PERSONALITY_ORDER.find((p) => p.id === localPersonalityId.value) || PERSONALITY_ORDER[0],
)

const statusLabel = computed(() => {
  if (manualRecording.value) return '收音中 · 说完自动发送'
  if (micStatusNote.value) return micStatusNote.value
  if (isUserSpeaking.value) return '正在倾听...'
  if (handsFreeActive.value && props.status === 'idle') return '免提在线 · 开口即聊'
  switch (props.status) {
    case 'listening':
      return '正在倾听...'
    case 'thinking':
      return isMossVisualOrVoice.value ? '550W 推演中...' : '思考中...'
    case 'speaking':
      return '播报中 · 开口或轻触可打断'
    default:
      return `${currentVoiceMeta.value.short} · ${currentPersonalityMeta.value.short}`
  }
})

async function setBackendVoice(
  preset: VoicePresetId,
  preview = true,
  extra?: { avatar_id?: string; personality?: PersonalityId },
) {
  localVoiceId.value = preset
  try {
    await fetch('/api/tts/voice', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ preset, preview, ...extra }),
    })
  } catch {}
}

async function selectAvatarModel(preset: AvatarPreset) {
  activeAvatarId.value = preset.id
  activePopover.value = 'none'
  try {
    localStorage.setItem('tibet_copilot_live2d', preset.id)
  } catch {}

  const nextP: PersonalityId =
    preset.id === 'moss_core'
      ? 'moss_scifi'
      : preset.category === 'male'
        ? 'calm_veteran'
        : 'lively_cute'
  localPersonalityId.value = nextP

  await setBackendVoice(preset.recommendedVoice, true, {
    avatar_id: preset.id,
    personality: nextP,
  })
}

async function selectPersonality(pid: PersonalityId) {
  localPersonalityId.value = pid
  const nextVoice = pid === 'moss_scifi' ? 'moss' : localVoiceId.value
  await setBackendVoice(nextVoice, false, { personality: pid })
}

async function toggleAutoMossHazard() {
  const nextVal = !localAutoMoss.value
  localAutoMoss.value = nextVal
  try {
    await fetch('/api/tts/voice', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ auto_moss_hazard: nextVal, preview: nextVal }),
    })
  } catch {}
}

function handleStageTap() {
  if (activePopover.value !== 'none') {
    activePopover.value = 'none'
    return
  }
  if (props.status === 'speaking') {
    emit('interrupt')
  } else if (activeAvatarId.value !== 'moss_core') {
    live2dStageRef.value?.playGesture(Math.random() < 0.5 ? 'greeting' : 'special')
  }
}

function submitText(withPhoto = false) {
  const t = customInput.value.trim()
  if (!t) return
  emit('speechOnset')
  emit('send', t, withPhoto)
  customInput.value = ''
  activePopover.value = 'none'
}

function runQuickPrompt(text: string, withPhoto = false, slots?: string[]) {
  activePopover.value = 'none'
  if (withPhoto && activeAvatarId.value !== 'moss_core') {
    live2dStageRef.value?.playGesture('special')
  }
  emit('speechOnset')
  emit('send', text, withPhoto, slots)
}
</script>

<template>
  <section class="avatar-pane" :class="{ 'moss-theme': isMossVisualOrVoice }">
    <!-- 极简一行顶栏：左侧角色与状态，右侧唯一『形象与声音』入口 -->
    <header class="avatar-header">
      <div class="persona-info">
        <span
          class="pulse-dot"
          :class="{ live: handsFreeActive || effectiveStatus === 'speaking' }"
          :style="{ background: auraColor, boxShadow: `0 0 10px ${auraColor}` }"
        ></span>
        <div class="persona-titles">
          <span class="persona-name">{{ currentPreset.icon }} {{ currentPreset.name }}</span>
          <span class="status-sub">{{ statusLabel }}</span>
        </div>
      </div>

      <button
        class="studio-trigger"
        :class="{ active: activePopover === 'studio', moss: isMossVisualOrVoice }"
        @click.stop="activePopover = activePopover === 'studio' ? 'none' : 'studio'"
      >
        {{ activePopover === 'studio' ? '收起设置 ✕' : '🎭 形象与声音' }}
      </button>
    </header>

    <!-- 纯净大视野角色舞台（无悬浮杂物遮挡角色头部） -->
    <div class="character-stage">
      <!-- 统一可滚动的「形象 · 音色 · 性格」设置抽屉 -->
      <div v-if="activePopover === 'studio'" class="studio-drawer" @click.stop>
        <div class="studio-section">
          <div class="sec-head">
            <span>1. 选择副驾形象 (11款离线内置)</span>
            <div class="filter-tabs">
              <button class="ftab" :class="{ active: drawerFilter === 'all' }" @click="drawerFilter = 'all'">全部</button>
              <button class="ftab" :class="{ active: drawerFilter === 'female' }" @click="drawerFilter = 'female'">女生(5)</button>
              <button class="ftab" :class="{ active: drawerFilter === 'male' }" @click="drawerFilter = 'male'">男生(4)</button>
              <button class="ftab" :class="{ active: drawerFilter === 'special' }" @click="drawerFilter = 'special'">科幻/萌宠</button>
            </div>
          </div>
          <div class="model-grid">
            <button
              v-for="item in filteredPresets"
              :key="item.id"
              class="model-card"
              :class="{
                selected: item.id === activeAvatarId,
                'moss-card': item.id === 'moss_core',
              }"
              @click="selectAvatarModel(item)"
            >
              <div class="card-top">
                <span>{{ item.icon }}</span>
                <span class="card-title">{{ item.name }}</span>
                <span class="card-tag">{{ item.badge }}</span>
              </div>
              <div class="card-desc">{{ item.desc }}</div>
            </button>
          </div>
        </div>

        <div class="studio-section">
          <div class="sec-label">2. 语音声线 (也可直接对AI说“换成温柔女声/陕西话/MOSS”)</div>
          <div class="option-pills">
            <button
              v-for="v in VOICE_ORDER"
              :key="v.id"
              class="opt-pill"
              :class="{ active: localVoiceId === v.id, moss: v.id === 'moss' && localVoiceId === 'moss' }"
              @click="setBackendVoice(v.id, true)"
            >
              {{ v.short }}
            </button>
          </div>
        </div>

        <div class="studio-section">
          <div class="sec-label">3. 聊天性格 & 高危路段 MOSS 接管</div>
          <div class="option-pills">
            <button
              v-for="p in PERSONALITY_ORDER"
              :key="p.id"
              class="opt-pill"
              :class="{ active: localPersonalityId === p.id }"
              @click="selectPersonality(p.id)"
            >
              {{ p.short }}
            </button>
            <button
              class="opt-pill"
              :class="{ active: localAutoMoss, moss: localAutoMoss }"
              @click="toggleAutoMossHazard"
            >
              ⚡ 险段自动切MOSS: {{ localAutoMoss ? '已开启' : '关闭' }}
            </button>
          </div>
        </div>

        <div class="studio-section">
          <div class="sec-head">
            <span>4. 车内抗噪 · 麦克风切换 & 主驾声纹锁 (GTCRN + 3D-Speaker)</span>
            <button class="ftab" @click="refreshAudioDevices">刷新设备</button>
          </div>
          <div class="mic-select-row">
            <select
              class="mic-select"
              :value="selectedMicDeviceId"
              @change="selectMicDevice(($event.target as HTMLSelectElement).value)"
            >
              <option value="">自动默认 (平板自带麦 / 当前系统默认外接麦)</option>
              <option v-for="m in audioInputs" :key="m.deviceId" :value="m.deviceId">
                {{ m.isWirelessOrExternal ? '📡 无线/外接: ' : '🎙️ 本机: ' }}{{ m.label }}
              </option>
            </select>
          </div>

          <div class="vp-box">
            <div class="vp-status">
              <template v-if="voiceprint?.enrolled">
                <span class="vp-badge" :class="{ on: voiceprint.enabled }">
                  {{ voiceprint.enabled ? `🛡️ 声纹锁已开启 (${voiceprint.sample_count}条样本)` : '🔓 声纹锁已暂停 (放行所有人声)' }}
                </span>
                <span class="vp-desc">自动拦截原车音响歌手人声与高德导航女声播报</span>
              </template>
              <template v-else>
                <span class="vp-badge">🔓 未录入声纹 (当前默认放行所有人声)</span>
                <span class="vp-desc">上车后可录 4 秒你的声音开启声纹锁，平板麦与无线麦均可叠加录入</span>
              </template>
            </div>
            <div class="option-pills">
              <button
                class="opt-pill active"
                :disabled="isEnrollingVoiceprint"
                @click="enrollDriverVoiceprint"
              >
                {{ isEnrollingVoiceprint ? '⏺ 正在采集4秒声纹...' : (voiceprint?.enrolled ? '➕ 补录当前麦克风样本' : '🎙️ 录4秒主驾声纹') }}
              </button>
              <button
                v-if="voiceprint?.enrolled"
                class="opt-pill"
                @click="toggleVoiceprintLock"
              >
                {{ voiceprint.enabled ? '暂停过滤' : '恢复开启' }}
              </button>
              <button
                v-if="voiceprint?.enrolled"
                class="opt-pill"
                @click="resetVoiceprint"
              >
                清除声纹
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- 呼吸声波光环 -->
      <div
        v-if="activeAvatarId !== 'moss_core'"
        class="aura-halo"
        :style="{
          borderColor: `${auraColor}66`,
          transform: `scale(${1 + reactiveEnergy * 0.14})`,
          boxShadow: `0 0 ${24 + reactiveEnergy * 46}px ${auraColor}30`,
        }"
      ></div>

      <!-- MOSS 550W 红眼核心 或 Live2D 角色 -->
      <MossCoreStage
        v-if="activeAvatarId === 'moss_core'"
        :emotion="emotion"
        :status="effectiveStatus"
        :mouth-open="mouthOpen"
        :mouth-vowels="mouthVowels"
        :mic-volume="micVolume"
        @stage-tap="handleStageTap"
      />
      <Live2dAvatarCanvas
        v-else
        ref="live2dStageRef"
        :avatar-id="activeAvatarId"
        :emotion="emotion"
        :status="effectiveStatus"
        :mouth-open="mouthOpen"
        :mouth-vowels="mouthVowels"
        :mic-volume="micVolume"
        @stage-tap="handleStageTap"
      />

      <!-- 紧凑通透的底部对话字幕层 -->
      <div class="subtitle-box" :class="{ 'moss-border': isMossVisualOrVoice }" @click.stop>
        <div v-if="toolActionBadge || recallBadge || mossTakeoverActive" class="badge-row">
          <span v-if="toolActionBadge" class="mini-badge green">{{ toolActionBadge }}</span>
          <span v-if="mossTakeoverActive" class="mini-badge red">🔴 550W MOSS 领航接管</span>
          <span v-if="recallBadge" class="mini-badge amber">{{ recallBadge.label }}</span>
        </div>
        <div v-if="userTranscript" class="user-line">我：{{ userTranscript }}</div>
        <div class="assistant-line">{{ subtitle }}</div>
      </div>

      <!-- 按需弹出的快捷测试指令微菜单 (默认收起，保持主界面清爽) -->
      <div v-if="activePopover === 'prompts'" class="prompts-popover" @click.stop>
        <button class="p-item" @click="runQuickPrompt('查一下我现在具体在哪条街、外面实时多少度？附近哪有加油站？')">
          📍 查当前街道、实时气温与附近加油站
        </button>
        <button class="p-item" @click="runQuickPrompt('拍一下左边窗外风景，记一句旅途碎碎念手账！', true, ['left'])">
          📸 拍车窗风景记手账
        </button>
        <button class="p-item" @click="runQuickPrompt('开车有点困了，把人物换成公子达达利亚，性格切换成搞笑损友陪我唠两句！')">
          🛠️ 语音换男搭档 + 搞笑损友性格
        </button>
        <button class="p-item moss" @click="runQuickPrompt('切换成流浪地球MOSS模型和科幻音色，汇报当前海拔与前方路况！')">
          🔴 语音变身流浪地球 MOSS 550W
        </button>
        <button class="p-item" @click="runQuickPrompt('帮我跑一遍发车自检，看看还有哪些接口没配好？')">
          🩺 语音播报系统自检
        </button>
      </div>
    </div>

    <!-- 底部一体化豆包式对讲底栏 (大按钮盲操友好，绝不被截断) -->
    <footer class="dock-bar">
      <button
        class="call-btn"
        :class="{ active: handsFreeActive, speaking: isUserSpeaking }"
        :style="
          handsFreeActive
            ? {
                boxShadow: `0 0 ${8 + Math.round(micVolume * 22)}px rgba(52, 211, 153, ${0.22 + micVolume * 0.65})`,
              }
            : undefined
        "
        title="开启豆包式免提连续语音通话：开口即聊，>250ms即刻打断"
        @click="toggleHandsFree"
      >
        {{
          handsFreeActive
            ? isTranscribing
              ? '⏳ 识别中...'
              : isUserSpeaking
                ? '🎙️ 正在听...'
                : '🟢 免提中'
            : '🎙️ 免提通话'
        }}
      </button>

      <button
        class="icon-btn"
        :class="{ active: manualRecording }"
        title="单次按一下说话"
        @click="toggleManualRecording"
      >
        {{ manualRecording ? '⏹ 结束' : '按住/点说' }}
      </button>

      <input
        v-model="customInput"
        class="chat-input"
        type="text"
        placeholder="直接说话或输入指令..."
        @keydown.enter="submitText(false)"
      />

      <button v-if="customInput.trim()" class="send-btn" @click="submitText(false)">发送</button>
      <button
        v-else
        class="icon-btn"
        :class="{ active: activePopover === 'prompts' }"
        title="展开常用语音示例指令"
        @click.stop="activePopover = activePopover === 'prompts' ? 'none' : 'prompts'"
      >
        💡 示例
      </button>
    </footer>
  </section>
</template>

<style scoped>
.avatar-pane {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  background: radial-gradient(circle at 50% 38%, #122438 0%, #0b111e 48%, #090a0f 82%);
  border-right: 1px solid var(--border-subtle);
  padding: 12px 14px;
  gap: 10px;
  transition: background 0.35s ease;
}

.avatar-pane.moss-theme {
  background: radial-gradient(circle at 50% 38%, #280c11 0%, #12080c 50%, #090a0f 82%);
}

.avatar-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.persona-info {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.pulse-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex-shrink: 0;
}

.pulse-dot.live {
  animation: livePulse 1.4s infinite ease-in-out;
}

@keyframes livePulse {
  0%,
  100% {
    transform: scale(0.9);
  }
  50% {
    transform: scale(1.25);
  }
}

.persona-titles {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.persona-name {
  font-weight: 700;
  font-size: 15px;
  color: #f8fafc;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.status-sub {
  font-size: 11.5px;
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.studio-trigger {
  flex-shrink: 0;
  background: rgba(20, 28, 43, 0.85);
  color: #e2e8f0;
  border: 1px solid rgba(148, 163, 184, 0.25);
  border-radius: 99px;
  padding: 6px 13px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.15s ease;
}

.studio-trigger.active,
.studio-trigger:hover {
  background: rgba(13, 148, 136, 0.28);
  border-color: var(--accent-cyan);
  color: #ffffff;
}

.studio-trigger.moss {
  border-color: rgba(239, 68, 68, 0.48);
  color: #fecaca;
}

.character-stage {
  position: relative;
  flex: 1 1 260px;
  min-height: 240px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 16px;
  overflow: hidden;
}

/* 统一设置抽屉：支持完整触屏与滚轮上下滚动 */
.studio-drawer {
  position: absolute;
  inset: 4px;
  z-index: 10;
  background: rgba(9, 12, 20, 0.96);
  border: 1px solid rgba(45, 212, 191, 0.34);
  backdrop-filter: blur(16px);
  border-radius: 14px;
  padding: 12px;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  touch-action: pan-y;
  overscroll-behavior: contain;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.studio-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sec-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  font-weight: 700;
  color: #99f6e4;
}

.sec-label {
  font-size: 12px;
  font-weight: 700;
  color: #99f6e4;
}

.filter-tabs {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}

.ftab {
  background: rgba(30, 41, 59, 0.7);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 99px;
  padding: 3px 9px;
  font-size: 11px;
  cursor: pointer;
}

.ftab.active {
  background: rgba(13, 148, 136, 0.35);
  border-color: #2dd4bf;
  color: #ffffff;
}

.model-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.model-card {
  text-align: left;
  background: rgba(30, 41, 59, 0.52);
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 10px;
  padding: 8px 9px;
  cursor: pointer;
  transition: all 0.14s ease;
}

.model-card:hover {
  border-color: rgba(45, 212, 191, 0.5);
}

.model-card.selected {
  border-color: #2dd4bf;
  background: rgba(13, 148, 136, 0.24);
}

.model-card.moss-card {
  grid-column: span 2;
  border-color: rgba(239, 68, 68, 0.36);
  background: rgba(69, 10, 10, 0.38);
}

.card-top {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-bottom: 2px;
}

.card-title {
  font-size: 12.5px;
  font-weight: 700;
  color: #f8fafc;
}

.card-tag {
  margin-left: auto;
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 99px;
  background: rgba(15, 23, 42, 0.65);
  color: #94a3b8;
}

.card-desc {
  font-size: 10.5px;
  color: #94a3b8;
  line-height: 1.3;
}

.option-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.opt-pill {
  background: rgba(30, 41, 59, 0.6);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
}

.opt-pill.active {
  background: rgba(13, 148, 136, 0.3);
  border-color: #2dd4bf;
  color: #ffffff;
}

.opt-pill.moss {
  background: rgba(185, 28, 28, 0.32);
  border-color: #ef4444;
  color: #fecaca;
}

.mic-select-row {
  display: flex;
  gap: 6px;
}

.mic-select {
  width: 100%;
  background: rgba(20, 28, 43, 0.9);
  color: #e2e8f0;
  border: 1px solid rgba(148, 163, 184, 0.25);
  border-radius: 8px;
  padding: 7px 10px;
  font-size: 12px;
  outline: none;
}

.vp-box {
  background: rgba(20, 28, 43, 0.55);
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 10px;
  padding: 9px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.vp-status {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.vp-badge {
  font-size: 12px;
  font-weight: 700;
  color: #cbd5e1;
}

.vp-badge.on {
  color: #6ee7b7;
}

.vp-desc {
  font-size: 11px;
  color: #94a3b8;
}

.aura-halo {
  position: absolute;
  width: 236px;
  height: 236px;
  top: 12%;
  border-radius: 50%;
  border: 1.5px solid var(--accent-cyan);
  transition: transform 0.08s ease-out, box-shadow 0.08s ease-out;
  pointer-events: none;
  z-index: 0;
}

.subtitle-box {
  position: absolute;
  left: 8px;
  right: 8px;
  bottom: 6px;
  z-index: 3;
  max-height: 36%;
  overflow-y: auto;
  touch-action: pan-y;
  background: rgba(9, 10, 15, 0.82);
  border: 1px solid rgba(148, 163, 184, 0.2);
  backdrop-filter: blur(10px);
  border-radius: 13px;
  padding: 9px 13px;
}

.subtitle-box.moss-border {
  border-color: rgba(239, 68, 68, 0.45);
}

.badge-row {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-bottom: 4px;
}

.mini-badge {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 8px;
  border-radius: 99px;
}

.mini-badge.green {
  color: #6ee7b7;
  background: rgba(16, 185, 129, 0.2);
}

.mini-badge.red {
  color: #fecaca;
  background: rgba(185, 28, 28, 0.3);
}

.mini-badge.amber {
  color: #fde68a;
  background: rgba(245, 158, 11, 0.18);
}

.user-line {
  font-size: 11.5px;
  color: var(--accent-cyan);
  margin-bottom: 2px;
}

.assistant-line {
  font-size: 14px;
  line-height: 1.45;
  color: #f8fafc;
}

.prompts-popover {
  position: absolute;
  right: 8px;
  bottom: 8px;
  width: min(320px, calc(100% - 16px));
  z-index: 9;
  background: rgba(12, 17, 28, 0.96);
  border: 1px solid rgba(45, 212, 191, 0.35);
  border-radius: 12px;
  padding: 7px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.7);
}

.p-item {
  text-align: left;
  background: rgba(30, 41, 59, 0.6);
  color: #e2e8f0;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 12px;
  cursor: pointer;
}

.p-item:hover {
  border-color: var(--accent-cyan);
  background: rgba(13, 148, 136, 0.24);
}

.p-item.moss {
  border-color: rgba(239, 68, 68, 0.35);
  color: #fecaca;
}

.dock-bar {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-shrink: 0;
}

.call-btn {
  background: rgba(16, 185, 129, 0.18);
  color: #6ee7b7;
  border: 1px solid rgba(52, 211, 153, 0.45);
  border-radius: 11px;
  padding: 0 13px;
  font-weight: 700;
  font-size: 13px;
  cursor: pointer;
  height: 42px;
  white-space: nowrap;
  transition: all 0.16s ease;
}

.call-btn.active {
  background: rgba(16, 185, 129, 0.3);
  color: #ecfdf5;
  border-color: #34d399;
}

.call-btn.speaking {
  background: rgba(16, 185, 129, 0.45);
  box-shadow: 0 0 16px rgba(52, 211, 153, 0.45);
}

.icon-btn {
  background: var(--bg-panel-elevated);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
  border-radius: 11px;
  padding: 0 11px;
  font-weight: 600;
  font-size: 12px;
  cursor: pointer;
  height: 42px;
  white-space: nowrap;
}

.icon-btn.active {
  border-color: var(--accent-cyan);
  color: #99f6e4;
  background: rgba(45, 212, 191, 0.16);
}

.chat-input {
  flex: 1;
  min-width: 0;
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 11px;
  padding: 0 12px;
  color: var(--text-primary);
  font-size: 13px;
  height: 42px;
  outline: none;
}

.chat-input:focus {
  border-color: var(--accent-cyan);
}

.send-btn {
  background: #0d9488;
  color: #ffffff;
  border: none;
  border-radius: 11px;
  padding: 0 14px;
  font-weight: 600;
  font-size: 13px;
  height: 42px;
  cursor: pointer;
  white-space: nowrap;
}
</style>
