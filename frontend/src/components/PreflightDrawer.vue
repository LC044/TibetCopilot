<script setup lang="ts">
/**
 * 非阻塞式「多任务大模型省钱路由设置 & 发车前全栈模块自检」双标签内联抽屉：
 * - 严格遵守 AGENTS.md 零阻塞弹窗与 OLED 暗黑防眩光红线；
 * - 支持在界面直接为 4 类不同任务配置不同厂商/规格的大模型以节约成本：
 *   1) 日常语音对话 & 工具调用 (高频主模型，支持任意 OpenAI 兼容接口或纯本地免费模式)
 *   2) 车窗拍照看雪山 & 路况 (支持一键复用多模态主模型、单独指定高精视觉模型、或走本地免费多模态)
 *   3) 慢脑后台记忆提炼 & 编年史润色 (默认走本地免费模型 0 账单，也可指定免费/低价 Flash 小模型)
 *   4) L3 川藏无人区断网 & 首包超时熔断本地兜底引擎
 */
import { onMounted, reactive, ref } from 'vue'
import type { PreflightReport } from '../composables/useCopilotWs'

interface ProviderTemplate {
  id: string
  label: string
  base_url: string
  recommended_chat_model: string
  recommended_unified_model: string
  recommended_cheap_model: string
  supports_vision_default: boolean
  hint: string
}

interface SlotTestResult {
  testing: boolean
  ok?: boolean
  text: string
}

const props = defineProps<{
  report: PreflightReport | null
  gpsSource: 'phone_push' | 'usb_serial' | 'mock_g318'
}>()

const emit = defineEmits<{
  (e: 'close'): void
}>()

const activeTab = ref<'models' | 'preflight'>('models')
const copiedKey = ref<string>('')
const testNote = ref<string>('')
const announcing = ref<boolean>(false)

const loadingConfig = ref<boolean>(false)
const savingConfig = ref<boolean>(false)
const saveBanner = ref<{ ok: boolean; msg: string } | null>(null)
const templates = ref<ProviderTemplate[]>([])
const installedLocalModels = ref<string[]>([])

const form = reactive({
  chat: {
    mode: 'cloud' as 'cloud' | 'local_only',
    provider_label: '阿里百炼',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen-plus',
    api_key: '',
    has_api_key: false,
    api_key_masked: '',
    clear_api_key: false,
    supports_vision: true,
    enable_tools: true,
  },
  vision: {
    mode: 'inherit_chat' as 'inherit_chat' | 'custom' | 'local_only',
    provider_label: '火山豆包',
    base_url: 'https://ark.cn-beijing.volces.com/api/v3',
    model: 'doubao-seed-1-6-250615',
    api_key: '',
    has_api_key: false,
    api_key_masked: '',
    clear_api_key: false,
  },
  background: {
    mode: 'local_only' as 'local_only' | 'inherit_chat' | 'custom',
    provider_label: '智谱GLM',
    base_url: 'https://open.bigmodel.cn/api/paas/v4',
    model: 'glm-4-flash',
    api_key: '',
    has_api_key: false,
    api_key_masked: '',
    clear_api_key: false,
  },
  offline: {
    base_url: 'http://127.0.0.1:11434/v1',
    model: 'qwen3.5:9b',
    first_token_timeout_sec: 2.2,
  },
})

const slotTests = reactive<Record<'chat' | 'vision' | 'background' | 'offline', SlotTestResult>>({
  chat: { testing: false, text: '' },
  vision: { testing: false, text: '' },
  background: { testing: false, text: '' },
  offline: { testing: false, text: '' },
})

function applyServerConfig(data: any) {
  if (Array.isArray(data.templates)) templates.value = data.templates
  if (Array.isArray(data.installed_local_models)) installedLocalModels.value = data.installed_local_models
  const s = data.slots
  if (!s) return

  if (s.chat) {
    form.chat.mode = s.chat.mode === 'local_only' ? 'local_only' : 'cloud'
    form.chat.provider_label = s.chat.provider_label || ''
    form.chat.base_url = s.chat.base_url || ''
    form.chat.model = s.chat.model || ''
    form.chat.has_api_key = Boolean(s.chat.has_api_key)
    form.chat.api_key_masked = s.chat.api_key_masked || ''
    form.chat.api_key = ''
    form.chat.clear_api_key = false
    form.chat.supports_vision = Boolean(s.chat.supports_vision)
    form.chat.enable_tools = s.chat.enable_tools !== false
  }
  if (s.vision) {
    form.vision.mode = s.vision.mode || 'inherit_chat'
    form.vision.provider_label = s.vision.provider_label || ''
    form.vision.base_url = s.vision.base_url || ''
    form.vision.model = s.vision.model || ''
    form.vision.has_api_key = Boolean(s.vision.has_api_key)
    form.vision.api_key_masked = s.vision.api_key_masked || ''
    form.vision.api_key = ''
    form.vision.clear_api_key = false
  }
  if (s.background) {
    form.background.mode = s.background.mode || 'local_only'
    form.background.provider_label = s.background.provider_label || ''
    form.background.base_url = s.background.base_url || ''
    form.background.model = s.background.model || ''
    form.background.has_api_key = Boolean(s.background.has_api_key)
    form.background.api_key_masked = s.background.api_key_masked || ''
    form.background.api_key = ''
    form.background.clear_api_key = false
  }
  if (s.offline) {
    form.offline.base_url = s.offline.base_url || 'http://127.0.0.1:11434/v1'
    form.offline.model = s.offline.model || 'qwen3.5:9b'
    form.offline.first_token_timeout_sec = Number(s.offline.first_token_timeout_sec || 2.2)
  }
}

async function fetchLlmConfig() {
  loadingConfig.value = true
  try {
    const res = await fetch('/api/llm/config')
    if (res.ok) {
      const data = await res.json()
      applyServerConfig(data)
    }
  } catch {
  } finally {
    loadingConfig.value = false
  }
}

function buildSlotsPayload() {
  return {
    chat: {
      mode: form.chat.mode,
      provider_label: form.chat.provider_label,
      base_url: form.chat.base_url,
      model: form.chat.model,
      api_key: form.chat.api_key,
      clear_api_key: form.chat.clear_api_key,
      supports_vision: form.chat.supports_vision,
      enable_tools: form.chat.enable_tools,
    },
    vision: {
      mode: form.vision.mode,
      provider_label: form.vision.provider_label,
      base_url: form.vision.base_url,
      model: form.vision.model,
      api_key: form.vision.api_key,
      clear_api_key: form.vision.clear_api_key,
    },
    background: {
      mode: form.background.mode,
      provider_label: form.background.provider_label,
      base_url: form.background.base_url,
      model: form.background.model,
      api_key: form.background.api_key,
      clear_api_key: form.background.clear_api_key,
    },
    offline: {
      base_url: form.offline.base_url,
      model: form.offline.model,
      first_token_timeout_sec: Number(form.offline.first_token_timeout_sec || 2.2),
    },
  }
}

async function saveLlmConfig() {
  savingConfig.value = true
  saveBanner.value = null
  try {
    const res = await fetch('/api/llm/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slots: buildSlotsPayload() }),
    })
    const data = await res.json()
    if (data.ok) {
      applyServerConfig(data)
      saveBanner.value = { ok: true, msg: '✅ 多任务模型路由已保存并立即生效！' }
      setTimeout(() => {
        if (saveBanner.value?.ok) saveBanner.value = null
      }, 3600)
    } else {
      saveBanner.value = { ok: false, msg: '保存失败，请检查网络或服务状态' }
    }
  } catch {
    saveBanner.value = { ok: false, msg: '保存请求异常，请稍后重试' }
  } finally {
    savingConfig.value = false
  }
}

async function testSlot(slot: 'chat' | 'vision' | 'background' | 'offline') {
  slotTests[slot].testing = true
  slotTests[slot].text = '测速中...'
  try {
    const draftSlots = buildSlotsPayload()
    const res = await fetch('/api/llm/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        slot,
        draft_slots: draftSlots,
      }),
    })
    const data = await res.json()
    if (data.ok) {
      slotTests[slot].ok = true
      slotTests[slot].text = `✅ ${data.latency_ms}ms · ${data.model}`
    } else {
      slotTests[slot].ok = false
      slotTests[slot].text = `⚠️ ${data.error || '连接失败'}`
    }
  } catch {
    slotTests[slot].ok = false
    slotTests[slot].text = '⚠️ 请求超时或后端未响应'
  } finally {
    slotTests[slot].testing = false
  }
}

function applyTemplateToSlot(slot: 'chat' | 'vision' | 'background', tpl: ProviderTemplate) {
  if (slot === 'chat') {
    form.chat.mode = 'cloud'
    form.chat.provider_label = tpl.label.split(' ')[0]
    form.chat.base_url = tpl.base_url
    form.chat.supports_vision = tpl.supports_vision_default
    form.chat.model =
      form.vision.mode === 'inherit_chat' && tpl.supports_vision_default
        ? tpl.recommended_unified_model
        : tpl.recommended_chat_model
    slotTests.chat.text = ''
  } else if (slot === 'vision') {
    form.vision.mode = 'custom'
    form.vision.provider_label = tpl.label.split(' ')[0]
    form.vision.base_url = tpl.base_url
    form.vision.model = tpl.recommended_unified_model
    slotTests.vision.text = ''
  } else if (slot === 'background') {
    form.background.mode = 'custom'
    form.background.provider_label = tpl.label.split(' ')[0]
    form.background.base_url = tpl.base_url
    form.background.model = tpl.recommended_cheap_model
    slotTests.background.text = ''
  }
}

function applyMacroPreset(kind: 'unified_single' | 'cost_split' | 'pure_local') {
  if (kind === 'unified_single') {
    form.chat.mode = 'cloud'
    form.chat.supports_vision = true
    form.vision.mode = 'inherit_chat'
    form.background.mode = 'local_only'
    saveBanner.value = {
      ok: true,
      msg: '已切换为「单全模态模型全包」：只填下方1套主模型参数即可通吃聊天与看图，后台记忆走本地0费用（点保存生效）',
    }
  } else if (kind === 'cost_split') {
    form.chat.mode = 'cloud'
    form.vision.mode = 'custom'
    form.background.mode = 'local_only'
    saveBanner.value = {
      ok: true,
      msg: '已切换为「分任务省钱混搭」：高频聊天用低价模型，仅拍照时按需调视觉模型，后台走本地免费（点保存生效）',
    }
  } else {
    form.chat.mode = 'local_only'
    form.vision.mode = 'local_only'
    form.background.mode = 'local_only'
    saveBanner.value = {
      ok: true,
      msg: '已切换为「100%纯本地零费用」：所有对话、看图与记忆提炼全部使用本地模型，0云端账单（点保存生效）',
    }
  }
}

function markClearKey(slot: 'chat' | 'vision' | 'background') {
  form[slot].api_key = ''
  form[slot].has_api_key = false
  form[slot].api_key_masked = ''
  form[slot].clear_api_key = true
}

function keyPlaceholder(slot: 'chat' | 'vision' | 'background', allowInheritHint = false): string {
  const s = form[slot]
  if (s.clear_api_key) return '保存后将清空已存密钥，也可直接粘贴新 Key'
  if (s.has_api_key && s.api_key_masked) {
    return `已存密钥 ${s.api_key_masked}（留空保持不变，粘贴新 Key 覆盖）`
  }
  if (allowInheritHint) {
    return '粘贴 API Key（若与主对话模型同一平台可留空自动共用）'
  }
  return '粘贴任意 OpenAI 兼容平台 API Key (sk-...)'
}

async function copyUrl(text: string, key: string) {
  try {
    await navigator.clipboard.writeText(text)
    copiedKey.value = key
    setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = ''
    }, 2200)
  } catch {
    copiedKey.value = '请手动长按选中复制'
    setTimeout(() => (copiedKey.value = ''), 2500)
  }
}

async function triggerAiVoiceAnnounce() {
  announcing.value = true
  try {
    await fetch('/api/diagnostics/announce', { method: 'POST' })
  } catch {
  } finally {
    setTimeout(() => (announcing.value = false), 800)
  }
}

async function sendSamplePhoneGps() {
  try {
    const res = await fetch('/api/gps/push', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        lat: 30.0731,
        lng: 101.8039,
        alt: 4298.0,
        speed_kmh: 36.5,
        heading_deg: 268.0,
        satellites: 21,
        device: 'mobile_gps_test',
      }),
    })
    const data = await res.json()
    if (data.ok) {
      testNote.value = `已收到手机直推包 (#${data.packets_received} · 海拔 ${data.altitude_m}m)`
      setTimeout(() => (testNote.value = ''), 3200)
    }
  } catch {}
}

async function resumeSimCruise() {
  try {
    await fetch('/api/sim/control', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scenario: 'zheduoshan', speed_multiplier: 8 }),
    })
    testNote.value = '已切回桌面仿真巡航'
    setTimeout(() => (testNote.value = ''), 2400)
  } catch {}
}

onMounted(() => {
  void fetchLlmConfig()
})
</script>

<template>
  <section class="preflight-panel">
    <!-- 顶部标签切换栏 + 保存/收起 -->
    <div class="pf-header">
      <div class="pf-tabs">
        <button
          class="tab-pill"
          :class="{ active: activeTab === 'models' }"
          @click="activeTab = 'models'"
        >
          🧠 大模型路由设置 (分任务省钱)
        </button>
        <button
          class="tab-pill"
          :class="{ active: activeTab === 'preflight' }"
          @click="activeTab = 'preflight'"
        >
          🩺 发车模块自检
          <template v-if="report">({{ report.ready_count }}/{{ report.total_count }})</template>
        </button>
      </div>

      <div class="pf-actions">
        <button
          v-if="activeTab === 'models'"
          class="pf-btn save"
          :disabled="savingConfig"
          @click="saveLlmConfig"
        >
          {{ savingConfig ? '保存中...' : '💾 保存路由设置' }}
        </button>
        <button
          v-if="activeTab === 'preflight'"
          class="pf-btn accent"
          :disabled="announcing"
          @click="triggerAiVoiceAnnounce"
        >
          🔊 语音播报自检
        </button>
        <button class="pf-close" @click="emit('close')">收起 ✕</button>
      </div>
    </div>

    <!-- ==================== TAB 1: 多任务大模型省钱路由配置 ==================== -->
    <div v-if="activeTab === 'models'" class="models-body">
      <div class="macro-bar">
        <span class="macro-label">省钱方案快捷预设：</span>
        <button class="macro-chip" @click="applyMacroPreset('unified_single')">
          ✨ 单全模态模型全包 (一把Key)
        </button>
        <button class="macro-chip" @click="applyMacroPreset('cost_split')">
          💰 分任务混搭省钱 (低价聊天+按需看图)
        </button>
        <button class="macro-chip" @click="applyMacroPreset('pure_local')">
          🆓 100%纯本地零费用
        </button>
      </div>

      <div v-if="saveBanner" class="save-banner" :class="{ err: !saveBanner.ok }">
        {{ saveBanner.msg }}
      </div>

      <!-- 任务槽 1: 日常高频对话 & 工具调用 -->
      <div class="slot-card">
        <div class="slot-head">
          <div>
            <div class="slot-title">💬 任务1：日常语音对话 & 座舱工具调用 <span class="freq-tag">高频 ~80%</span></div>
            <div class="slot-sub">支持任意 OpenAI 兼容平台（百炼千问 / 火山豆包 / 硅基流动 / 智谱 / DeepSeek / Gemini 等）</div>
          </div>
          <div class="slot-test-group">
            <span v-if="slotTests.chat.text" class="test-badge" :class="{ ok: slotTests.chat.ok, fail: slotTests.chat.ok === false }">
              {{ slotTests.chat.text }}
            </span>
            <button class="pf-btn mini" :disabled="slotTests.chat.testing" @click="testSlot('chat')">
              ⚡ 测速
            </button>
          </div>
        </div>

        <div class="mode-row">
          <button
            class="mode-pill"
            :class="{ active: form.chat.mode === 'cloud' }"
            @click="form.chat.mode = 'cloud'"
          >
            ☁️ 使用云端兼容接口 (断网自动切本地)
          </button>
          <button
            class="mode-pill"
            :class="{ active: form.chat.mode === 'local_only' }"
            @click="form.chat.mode = 'local_only'"
          >
            🏠 直接走本地离线模型 (0 Token 费用)
          </button>
        </div>

        <template v-if="form.chat.mode === 'cloud'">
          <div class="tpl-row">
            <span class="tpl-label">一键填厂商地址：</span>
            <button
              v-for="tpl in templates"
              :key="tpl.id"
              class="tpl-chip"
              :title="tpl.hint"
              @click="applyTemplateToSlot('chat', tpl)"
            >
              {{ tpl.label }}
            </button>
          </div>

          <div class="field-grid">
            <label class="field-item">
              <span>接口地址 (Base URL)</span>
              <input v-model.trim="form.chat.base_url" type="text" placeholder="https://.../v1" />
            </label>
            <label class="field-item">
              <span>模型名称 (Model ID)</span>
              <input v-model.trim="form.chat.model" type="text" placeholder="如 qwen-plus / doubao-seed-1-6 / deepseek-chat" />
            </label>
            <label class="field-item full">
              <div class="key-label-row">
                <span>API Key</span>
                <button v-if="form.chat.has_api_key" type="button" class="clear-key-btn" @click="markClearKey('chat')">
                  清空已存 Key
                </button>
              </div>
              <input
                v-model.trim="form.chat.api_key"
                type="password"
                autocomplete="off"
                :placeholder="keyPlaceholder('chat')"
                @input="form.chat.clear_api_key = false"
              />
            </label>
          </div>

          <div class="toggle-row">
            <label class="check-label">
              <input v-model="form.chat.supports_vision" type="checkbox" />
              <span>👁️ 该模型原生支持图片输入（勾选后下方「车窗看图」可直接复用本模型，无需配第二个模型）</span>
            </label>
          </div>
        </template>
      </div>

      <!-- 任务槽 2: 车窗实拍识雪山 & 路况多模态 -->
      <div class="slot-card">
        <div class="slot-head">
          <div>
            <div class="slot-title">🏔️ 任务2：车窗拍照看雪山 & 路况识别 <span class="freq-tag">按需 ~10%</span></div>
            <div class="slot-sub">仅在语音喊拍照或途经核心观景台时触发；L2 弱网自动暂停上云防卡死</div>
          </div>
          <div class="slot-test-group">
            <span v-if="slotTests.vision.text" class="test-badge" :class="{ ok: slotTests.vision.ok, fail: slotTests.vision.ok === false }">
              {{ slotTests.vision.text }}
            </span>
            <button class="pf-btn mini" :disabled="slotTests.vision.testing" @click="testSlot('vision')">
              ⚡ 测速
            </button>
          </div>
        </div>

        <div class="mode-row">
          <button
            class="mode-pill"
            :class="{ active: form.vision.mode === 'inherit_chat' }"
            @click="form.vision.mode = 'inherit_chat'"
          >
            🔗 复用任务1主模型 (推荐·单模型通吃)
          </button>
          <button
            class="mode-pill"
            :class="{ active: form.vision.mode === 'custom' }"
            @click="form.vision.mode = 'custom'"
          >
            🎯 单独指定视觉模型 (主模型纯文本时按需调)
          </button>
          <button
            class="mode-pill"
            :class="{ active: form.vision.mode === 'local_only' }"
            @click="form.vision.mode = 'local_only'"
          >
            🏠 走本地免费多模态 (0费用)
          </button>
        </div>

        <template v-if="form.vision.mode === 'custom'">
          <div class="tpl-row">
            <span class="tpl-label">视觉厂商模板：</span>
            <button
              v-for="tpl in templates.filter((t) => t.id !== 'deepseek')"
              :key="tpl.id"
              class="tpl-chip"
              @click="applyTemplateToSlot('vision', tpl)"
            >
              {{ tpl.label }}
            </button>
          </div>

          <div class="field-grid">
            <label class="field-item">
              <span>视觉接口地址 (Base URL)</span>
              <input v-model.trim="form.vision.base_url" type="text" placeholder="https://.../v1" />
            </label>
            <label class="field-item">
              <span>视觉模型名称 (Vision Model)</span>
              <input v-model.trim="form.vision.model" type="text" placeholder="如 qwen-vl-max / doubao-seed-1-6 / glm-4v-flash" />
            </label>
            <label class="field-item full">
              <div class="key-label-row">
                <span>API Key（同平台可留空自动共用任务1密钥）</span>
                <button v-if="form.vision.has_api_key" type="button" class="clear-key-btn" @click="markClearKey('vision')">
                  清空独立 Key
                </button>
              </div>
              <input
                v-model.trim="form.vision.api_key"
                type="password"
                autocomplete="off"
                :placeholder="keyPlaceholder('vision', true)"
                @input="form.vision.clear_api_key = false"
              />
            </label>
          </div>
        </template>
      </div>

      <!-- 任务槽 3: 慢脑后台记忆提炼 & 编年史润色 -->
      <div class="slot-card">
        <div class="slot-head">
          <div>
            <div class="slot-title">🌙 任务3：慢脑后台记忆提炼 & 每日编年史 <span class="freq-tag save-tag">省钱重点</span></div>
            <div class="slot-sub">空闲时静默提炼共同梗与晚间旅程总结，对延迟不敏感，强烈推荐走本地免费模型或免费 Flash 小模型</div>
          </div>
          <div class="slot-test-group">
            <span v-if="slotTests.background.text" class="test-badge" :class="{ ok: slotTests.background.ok, fail: slotTests.background.ok === false }">
              {{ slotTests.background.text }}
            </span>
            <button class="pf-btn mini" :disabled="slotTests.background.testing" @click="testSlot('background')">
              ⚡ 测速
            </button>
          </div>
        </div>

        <div class="mode-row">
          <button
            class="mode-pill"
            :class="{ active: form.background.mode === 'local_only' }"
            @click="form.background.mode = 'local_only'"
          >
            🏠 走本地免费模型 (推荐·后台0账单)
          </button>
          <button
            class="mode-pill"
            :class="{ active: form.background.mode === 'inherit_chat' }"
            @click="form.background.mode = 'inherit_chat'"
          >
            🔗 复用任务1主模型
          </button>
          <button
            class="mode-pill"
            :class="{ active: form.background.mode === 'custom' }"
            @click="form.background.mode = 'custom'"
          >
            💸 单独配免费/超低价小模型
          </button>
        </div>

        <template v-if="form.background.mode === 'custom'">
          <div class="tpl-row">
            <span class="tpl-label">低价/免费模板：</span>
            <button
              v-for="tpl in templates"
              :key="tpl.id"
              class="tpl-chip"
              @click="applyTemplateToSlot('background', tpl)"
            >
              {{ tpl.label }}
            </button>
          </div>

          <div class="field-grid">
            <label class="field-item">
              <span>后台接口地址 (Base URL)</span>
              <input v-model.trim="form.background.base_url" type="text" placeholder="https://.../v1" />
            </label>
            <label class="field-item">
              <span>轻量模型名称 (Flash / Turbo / 7B)</span>
              <input v-model.trim="form.background.model" type="text" placeholder="如 glm-4-flash / qwen-turbo / Qwen2.5-7B-Instruct" />
            </label>
            <label class="field-item full">
              <div class="key-label-row">
                <span>API Key（同平台可留空共用任务1密钥）</span>
                <button v-if="form.background.has_api_key" type="button" class="clear-key-btn" @click="markClearKey('background')">
                  清空独立 Key
                </button>
              </div>
              <input
                v-model.trim="form.background.api_key"
                type="password"
                autocomplete="off"
                :placeholder="keyPlaceholder('background', true)"
                @input="form.background.clear_api_key = false"
              />
            </label>
          </div>
        </template>
      </div>

      <!-- 任务槽 4: L3 无人区断网 & 超时熔断本地引擎 -->
      <div class="slot-card">
        <div class="slot-head">
          <div>
            <div class="slot-title">🛡️ 任务4：L3 无人区断网 & 超时熔断本地保底 <span class="freq-tag">100%离线存活</span></div>
            <div class="slot-sub">进隧道无信号或云端首包超时自动无缝接管，支持本机或车内局域网算力盒 Ollama / LM Studio</div>
          </div>
          <div class="slot-test-group">
            <span v-if="slotTests.offline.text" class="test-badge" :class="{ ok: slotTests.offline.ok, fail: slotTests.offline.ok === false }">
              {{ slotTests.offline.text }}
            </span>
            <button class="pf-btn mini" :disabled="slotTests.offline.testing" @click="testSlot('offline')">
              ⚡ 测速
            </button>
          </div>
        </div>

        <div v-if="installedLocalModels.length > 0" class="tpl-row">
          <span class="tpl-label">检测到已装本地模型：</span>
          <button
            v-for="mName in installedLocalModels"
            :key="mName"
            class="tpl-chip"
            :class="{ selected: form.offline.model === mName }"
            @click="form.offline.model = mName"
          >
            {{ mName }}
          </button>
        </div>

        <div class="field-grid three">
          <label class="field-item">
            <span>本地推理地址 (Ollama /v1)</span>
            <input v-model.trim="form.offline.base_url" type="text" placeholder="http://127.0.0.1:11434/v1" />
          </label>
          <label class="field-item">
            <span>本地多模态模型名</span>
            <input v-model.trim="form.offline.model" type="text" placeholder="qwen3.5:9b 或 qwen3.5:4b" />
          </label>
          <label class="field-item">
            <span>云端超时熔断阈值 (秒)</span>
            <input v-model.number="form.offline.first_token_timeout_sec" type="number" step="0.2" min="0.8" max="15" />
          </label>
        </div>
      </div>

      <div class="bottom-save-row">
        <button class="pf-btn save wide" :disabled="savingConfig" @click="saveLlmConfig">
          {{ savingConfig ? '正在保存...' : '💾 保存全部模型路由配置（立即热生效）' }}
        </button>
      </div>
    </div>

    <!-- ==================== TAB 2: 发车前全模块自检 & 手机 GPS 直推 ==================== -->
    <template v-else-if="report">
      <div class="pf-subbar">
        <span v-if="testNote" class="pf-note">{{ testNote }}</span>
        <div class="pf-actions">
          <button class="pf-btn mini" @click="sendSamplePhoneGps">
            📱 联调测试手机GPS包
          </button>
          <button v-if="gpsSource === 'phone_push'" class="pf-btn mini" @click="resumeSimCruise">
            🧪 切回仿真轨迹
          </button>
        </div>
      </div>

      <div class="pf-grid">
        <div
          v-for="item in report.items"
          :key="item.id"
          class="pf-card"
          :class="item.status"
        >
          <div class="pf-card-top">
            <span class="status-dot" :class="item.status"></span>
            <span class="item-name">{{ item.name }}</span>
            <span class="item-badge" :class="item.status">{{ item.badge }}</span>
          </div>
          <div class="item-detail">{{ item.detail }}</div>
          <div v-if="item.fix_hint" class="item-fix">补齐方式：{{ item.fix_hint }}</div>
        </div>
      </div>

      <div class="phone-guide-box">
        <div class="guide-header">
          <span>📱 手机离线北斗/GPS 直推地址（同连车内热点，手机装开源 GPSLogger / Traccar 锁屏常驻推送，免公网）：</span>
        </div>
        <div class="url-row">
          <code class="url-code">{{ report.phone_gps_guide.gpslogger_url }}</code>
          <button
            class="pf-btn mini"
            @click="copyUrl(report.phone_gps_guide.gpslogger_url, 'gpslogger')"
          >
            {{ copiedKey === 'gpslogger' ? '已复制 ✓' : '复制 GPSLogger 地址' }}
          </button>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.preflight-panel {
  background: rgba(11, 16, 27, 0.98);
  border: 1px solid rgba(45, 212, 191, 0.38);
  border-radius: 14px;
  padding: 11px 13px;
  display: flex;
  flex-direction: column;
  gap: 9px;
  max-height: 74dvh;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  flex-shrink: 0;
}

.pf-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  position: sticky;
  top: -11px;
  background: rgba(11, 16, 27, 0.98);
  padding: 4px 0 7px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.14);
  z-index: 4;
}

.pf-tabs {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.tab-pill {
  background: rgba(15, 23, 42, 0.85);
  color: #94a3b8;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 9px;
  padding: 5px 11px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.tab-pill.active {
  background: rgba(13, 148, 136, 0.24);
  color: #99f6e4;
  border-color: rgba(45, 212, 191, 0.55);
}

.pf-subbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.pf-note {
  font-size: 11px;
  color: #6ee7b7;
  background: rgba(16, 185, 129, 0.18);
  border: 1px solid rgba(52, 211, 153, 0.4);
  padding: 2px 8px;
  border-radius: 99px;
}

.pf-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.pf-btn {
  background: rgba(30, 41, 59, 0.88);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 8px;
  padding: 5px 10px;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
}

.pf-btn:hover:not(:disabled) {
  border-color: #2dd4bf;
  color: #ffffff;
}

.pf-btn:disabled {
  opacity: 0.55;
  cursor: default;
}

.pf-btn.accent {
  background: rgba(13, 148, 136, 0.26);
  border-color: rgba(45, 212, 191, 0.5);
  color: #99f6e4;
}

.pf-btn.save {
  background: rgba(16, 185, 129, 0.24);
  border-color: rgba(52, 211, 153, 0.6);
  color: #a7f3d0;
  font-weight: 700;
}

.pf-btn.save.wide {
  width: 100%;
  padding: 8px 14px;
  font-size: 12.5px;
}

.pf-btn.mini {
  white-space: nowrap;
  padding: 4px 9px;
  font-size: 11px;
}

.pf-close {
  background: transparent;
  border: none;
  color: #94a3b8;
  font-size: 12px;
  cursor: pointer;
  padding: 2px 6px;
}

.models-body {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.macro-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  background: rgba(15, 23, 42, 0.65);
  padding: 6px 9px;
  border-radius: 9px;
  border: 1px solid rgba(56, 189, 248, 0.2);
}

.macro-label {
  font-size: 11px;
  color: #94a3b8;
  font-weight: 600;
}

.macro-chip {
  background: rgba(30, 41, 59, 0.9);
  color: #bae6fd;
  border: 1px solid rgba(56, 189, 248, 0.32);
  border-radius: 99px;
  padding: 3px 10px;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.macro-chip:hover {
  background: rgba(14, 116, 144, 0.35);
  color: #ffffff;
}

.save-banner {
  font-size: 11.5px;
  color: #a7f3d0;
  background: rgba(16, 185, 129, 0.16);
  border: 1px solid rgba(52, 211, 153, 0.42);
  padding: 6px 10px;
  border-radius: 8px;
}

.save-banner.err {
  color: #fecaca;
  background: rgba(239, 68, 68, 0.16);
  border-color: rgba(248, 113, 113, 0.45);
}

.slot-card {
  background: rgba(15, 23, 42, 0.78);
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 11px;
  padding: 9px 11px;
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.slot-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}

.slot-title {
  font-size: 12.5px;
  font-weight: 700;
  color: #f1f5f9;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.freq-tag {
  font-size: 10px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 99px;
  background: rgba(56, 189, 248, 0.16);
  color: #7dd3fc;
}

.freq-tag.save-tag {
  background: rgba(52, 211, 153, 0.16);
  color: #6ee7b7;
}

.slot-sub {
  font-size: 10.8px;
  color: #94a3b8;
  margin-top: 2px;
}

.slot-test-group {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.test-badge {
  font-size: 10.5px;
  padding: 2px 7px;
  border-radius: 99px;
  background: rgba(30, 41, 59, 0.9);
  color: #cbd5e1;
  max-width: 210px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.test-badge.ok {
  background: rgba(16, 185, 129, 0.18);
  color: #6ee7b7;
  border: 1px solid rgba(52, 211, 153, 0.35);
}

.test-badge.fail {
  background: rgba(239, 68, 68, 0.18);
  color: #fca5a5;
  border: 1px solid rgba(248, 113, 113, 0.35);
}

.mode-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.mode-pill {
  background: rgba(9, 13, 22, 0.78);
  color: #94a3b8;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 8px;
  padding: 4px 9px;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.mode-pill.active {
  background: rgba(45, 212, 191, 0.18);
  color: #99f6e4;
  border-color: rgba(45, 212, 191, 0.55);
}

.tpl-row {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.tpl-label {
  font-size: 10.5px;
  color: #94a3b8;
}

.tpl-chip {
  background: rgba(30, 41, 59, 0.75);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-radius: 6px;
  padding: 2px 7px;
  font-size: 10.5px;
  cursor: pointer;
}

.tpl-chip:hover,
.tpl-chip.selected {
  border-color: #38bdf8;
  color: #e0f2fe;
  background: rgba(14, 116, 144, 0.28);
}

.field-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
}

.field-grid.three {
  grid-template-columns: 1.5fr 1.1fr 0.8fr;
}

.field-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 10.8px;
  color: #cbd5e1;
}

.field-item.full {
  grid-column: 1 / -1;
}

.field-item input {
  background: rgba(9, 12, 20, 0.92);
  color: #f1f5f9;
  border: 1px solid rgba(148, 163, 184, 0.26);
  border-radius: 7px;
  padding: 5px 8px;
  font-size: 11.5px;
  outline: none;
}

.field-item input:focus {
  border-color: #2dd4bf;
}

.key-label-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.clear-key-btn {
  background: transparent;
  border: none;
  color: #fca5a5;
  font-size: 10.5px;
  cursor: pointer;
  padding: 0;
}

.toggle-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.check-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: #cbd5e1;
  cursor: pointer;
}

.bottom-save-row {
  padding-top: 2px;
}

.pf-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
}

.pf-card {
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 10px;
  padding: 7px 9px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.pf-card.ready {
  border-color: rgba(52, 211, 153, 0.28);
}

.pf-card.degraded {
  border-color: rgba(251, 191, 36, 0.32);
}

.pf-card.missing {
  border-color: rgba(248, 113, 113, 0.45);
}

.pf-card-top {
  display: flex;
  align-items: center;
  gap: 6px;
}

.status-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.status-dot.ready {
  background: #34d399;
  box-shadow: 0 0 8px rgba(52, 211, 153, 0.6);
}

.status-dot.degraded {
  background: #fbbf24;
  box-shadow: 0 0 8px rgba(251, 191, 36, 0.5);
}

.status-dot.missing {
  background: #f87171;
  box-shadow: 0 0 8px rgba(248, 113, 113, 0.6);
}

.item-name {
  font-size: 12px;
  font-weight: 700;
  color: #f1f5f9;
}

.item-badge {
  margin-left: auto;
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 99px;
}

.item-badge.ready {
  background: rgba(52, 211, 153, 0.15);
  color: #6ee7b7;
}

.item-badge.degraded {
  background: rgba(251, 191, 36, 0.16);
  color: #fde68a;
}

.item-badge.missing {
  background: rgba(248, 113, 113, 0.2);
  color: #fecaca;
}

.item-detail {
  font-size: 11px;
  color: #94a3b8;
  line-height: 1.35;
}

.item-fix {
  font-size: 10.5px;
  color: #fcd34d;
  line-height: 1.35;
}

.phone-guide-box {
  background: rgba(9, 13, 22, 0.88);
  border: 1px dashed rgba(56, 189, 248, 0.35);
  border-radius: 10px;
  padding: 7px 10px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.guide-header {
  font-size: 11px;
  color: #bae6fd;
  font-weight: 600;
}

.url-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.url-code {
  flex: 1;
  min-width: 0;
  overflow-x: auto;
  white-space: nowrap;
  font-family: monospace;
  font-size: 11px;
  color: #67e8f9;
  background: rgba(15, 23, 42, 0.85);
  padding: 4px 8px;
  border-radius: 6px;
}

@media (max-width: 960px) {
  .field-grid,
  .field-grid.three,
  .pf-grid {
    grid-template-columns: 1fr;
  }
}
</style>
