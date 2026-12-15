<script setup lang="ts">
import { computed, ref } from 'vue'
import AvatarStage from './components/AvatarStage.vue'
import PreflightDrawer from './components/PreflightDrawer.vue'
import TelemetryHud from './components/TelemetryHud.vue'
import RoadbookCard from './components/RoadbookCard.vue'
import WindowSnap from './components/WindowSnap.vue'
import { useCopilotWs } from './composables/useCopilotWs'
import { useTabletGps } from './composables/useTabletGps'
import { useWakeLock } from './composables/useWakeLock'

const {
  connected,
  copilotStatus,
  aiSpeakingOrTail,
  avatarEmotion,
  networkTier,
  quietRemainingMin,
  avatarModelId,
  personalityPreset,
  voicePreset,
  autoMossHazard,
  mossTakeoverActive,
  pendingGesture,
  toolActionBadge,
  subtitle,
  userTranscript,
  recallBadge,
  mouthOpen,
  mouthVowels,
  telemetry,
  preflight,
  voiceprint,
  blackboard,
  climb30m,
  routeContext,
  altitudeHistory,
  scenarios,
  latestSnapshot,
  capsules,
  chronicles,
  companionMemories,
  ensureAudioContext,
  setAudioDucked,
  notifySpeechOnset,
  sendUserText,
  sendInterrupt,
  refreshMemoryOverview,
} = useCopilotWs()

useWakeLock()
const { tabletGpsActive, tabletGpsNote, toggleTabletGps } = useTabletGps()
const showPreflightDrawer = ref(false)

// 将网络档位与GPS状态合并为单个清爽胶囊，点击可一键开关平板本机GPS
const unifiedLinkBadge = computed(() => {
  if (!connected.value) {
    return { text: '重连主机中...', cls: 'warn' }
  }
  const netStr =
    networkTier.value === 'L1' ? 'L1在线' : networkTier.value === 'L2' ? 'L2弱网' : 'L3离线'

  if (tabletGpsActive.value) {
    return {
      text: `${netStr} · 📍 ${tabletGpsNote.value || '本机GPS采集中'}`,
      cls: 'live',
    }
  }
  if (telemetry.gps_source === 'phone_push') {
    const stale = telemetry.phone_push_age_sec > 60
    return {
      text: stale ? `${netStr} · GPS断流` : `${netStr} · 📍 真GPS在线`,
      cls: stale ? 'warn' : 'live',
    }
  }
  if (telemetry.gps_source === 'usb_serial') {
    return { text: `${netStr} · 📡 北斗在线`, cls: 'live' }
  }
  return {
    text: `${netStr} · ${tabletGpsNote.value || '仿真定位 (点此开本机GPS)'}`,
    cls: 'sim',
  }
})

const preflightBadge = computed(() => {
  const pf = preflight.value
  if (!pf) return { text: '⚙️ 设置 · 自检', cls: 'pending' }
  if (pf.all_ready) {
    return { text: `⚙️ 设置 · 自检 ${pf.ready_count}/${pf.total_count}`, cls: 'ready' }
  }
  return {
    text: `⚙️ 设置 · 自检 ${pf.ready_count}/${pf.total_count}`,
    cls: 'gaps',
  }
})

async function toggleQuiet() {
  ensureAudioContext()
  const target = quietRemainingMin.value > 0 ? 0 : 30
  await fetch('/api/quiet', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ minutes: target }),
  }).catch(() => {})
}
</script>

<template>
  <main class="cockpit-grid" @pointerdown="ensureAudioContext">
    <!-- 左屏 44%: 纯净数字人舞台 + 底部语音对讲坞 (支持独立滚动，绝不裁切) -->
    <AvatarStage
      :avatar-model-id="avatarModelId"
      :personality-preset="personalityPreset"
      :emotion="avatarEmotion"
      :status="copilotStatus"
      :ai-speaking-or-tail="aiSpeakingOrTail"
      :persona-stance="blackboard.persona_stance"
      :trip-day="blackboard.trip_day"
      :mouth-open="mouthOpen"
      :mouth-vowels="mouthVowels"
      :voice-preset="voicePreset"
      :auto-moss-hazard="autoMossHazard"
      :moss-takeover-active="mossTakeoverActive"
      :pending-gesture="pendingGesture"
      :tool-action-badge="toolActionBadge"
      :subtitle="subtitle"
      :user-transcript="userTranscript"
      :recall-badge="recallBadge"
      :voiceprint="voiceprint"
      @speech-onset="notifySpeechOnset"
      @soft-duck="setAudioDucked"
      @send="(txt, photo, slots) => sendUserText(txt, photo, slots)"
      @interrupt="sendInterrupt"
    />

    <!-- 右屏 56%: 极简三卡片领航仪表 (海拔车速 / 前方路书 / 旅途手账) -->
    <section class="hud-pane">
      <header class="top-bar">
        <div class="status-left">
          <span class="day-pill">Day {{ blackboard.trip_day }}</span>
          <button
            class="link-pill"
            :class="unifiedLinkBadge.cls"
            title="点击开启或关闭平板本机北斗/GPS直采"
            @click="toggleTabletGps"
          >
            {{ unifiedLinkBadge.text }}
          </button>
          <span v-if="blackboard.cognitive_load === 'high'" class="hazard-pill">
            ⚠️ 急弯高负荷 · 闲聊已抑制
          </span>
        </div>

        <div class="status-right">
          <button v-if="copilotStatus === 'speaking'" class="ctrl-btn danger" @click="sendInterrupt">
            打断
          </button>
          <button class="ctrl-btn" :class="{ active: quietRemainingMin > 0 }" @click="toggleQuiet">
            {{ quietRemainingMin > 0 ? `静音(${quietRemainingMin}m)` : '静音' }}
          </button>
          <button
            class="ctrl-btn"
            :class="preflightBadge.cls"
            title="分任务大模型路由省钱设置、8大模块发车自检与手机GPS直推地址"
            @click="showPreflightDrawer = !showPreflightDrawer"
          >
            {{ preflightBadge.text }}
          </button>
        </div>
      </header>

      <PreflightDrawer
        v-if="showPreflightDrawer"
        :report="preflight"
        :gps-source="telemetry.gps_source"
        @close="showPreflightDrawer = false"
      />

      <div class="cards-stack">
        <TelemetryHud
          :altitude-m="telemetry.altitude_m"
          :climb30m="climb30m"
          :speed-kmh="telemetry.speed_kmh"
          :driving-min="telemetry.continuous_driving_min"
          :dist-to-lhasa-km="routeContext.dist_to_lhasa_km"
          :history="altitudeHistory"
        />

        <RoadbookCard
          :section-name="routeContext.current_section"
          :ahead="routeContext.ahead"
          :nearest-gas="routeContext.nearest_gas"
          :nearest-hospital="routeContext.nearest_hospital"
          :weather-brief="blackboard.prefetched_brief"
        />

        <WindowSnap
          :snapshot="latestSnapshot"
          :trip-day="blackboard.trip_day"
          :capsules="capsules"
          :chronicles="chronicles"
          :companion-memories="companionMemories"
          :scenarios="scenarios"
          :current-scenario="telemetry.scenario_name"
          :forced-tier="telemetry.forced_network_tier"
          @snap-ask="(slots) => { notifySpeechOnset(); sendUserText('帮我拍张照看看现在窗外是什么风景和路况！', true, slots) }"
          @refresh-memory="refreshMemoryOverview"
        />
      </div>
    </section>
  </main>
</template>

<style scoped>
.cockpit-grid {
  display: grid;
  grid-template-columns: 44fr 56fr;
  width: 100%;
  height: 100vh;
  height: 100dvh;
  min-height: 0;
  background: var(--bg-obsidian);
  overflow: hidden;
}

.hud-pane {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  padding: 12px 16px;
  gap: 10px;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
}

.cards-stack {
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex: 1;
  justify-content: space-between;
}

.top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.status-left {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  flex-wrap: wrap;
}

.status-right {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-shrink: 0;
  flex-wrap: nowrap;
}

.day-pill {
  font-size: 12px;
  font-weight: 800;
  padding: 5px 10px;
  border-radius: 99px;
  background: rgba(251, 191, 36, 0.16);
  color: #fde68a;
  border: 1px solid rgba(251, 191, 36, 0.36);
}

.link-pill {
  font-size: 12px;
  font-weight: 600;
  padding: 5px 12px;
  border-radius: 99px;
  cursor: pointer;
  transition: all 0.15s ease;
  background: var(--bg-panel);
  color: #cbd5e1;
  border: 1px solid var(--border-subtle);
}

.link-pill.live {
  background: rgba(16, 185, 129, 0.15);
  color: #6ee7b7;
  border-color: rgba(52, 211, 153, 0.4);
}

.link-pill.warn {
  background: rgba(248, 113, 113, 0.18);
  color: #fecaca;
  border-color: rgba(248, 113, 113, 0.45);
}

.hazard-pill {
  font-size: 11.5px;
  font-weight: 700;
  padding: 4px 10px;
  border-radius: 99px;
  background: rgba(248, 113, 113, 0.2);
  color: #fecaca;
  border: 1px solid rgba(248, 113, 113, 0.45);
}

.ctrl-btn {
  height: 34px;
  padding: 0 12px;
  border-radius: 99px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-panel-elevated);
  color: #cbd5e1;
  font-weight: 600;
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}

.ctrl-btn.active {
  background: rgba(56, 189, 248, 0.18);
  border-color: var(--accent-blue);
  color: #bae6fd;
}

.ctrl-btn.ready {
  border-color: rgba(52, 211, 153, 0.4);
  color: #6ee7b7;
}

.ctrl-btn.gaps {
  border-color: rgba(251, 191, 36, 0.38);
  color: #fde68a;
}

.ctrl-btn.danger {
  background: rgba(248, 113, 113, 0.22);
  border-color: #f87171;
  color: #fecaca;
}

@media (max-width: 860px) {
  .cockpit-grid {
    display: flex;
    flex-direction: column;
    overflow-y: auto;
    -webkit-overflow-scrolling: touch;
  }
  .cockpit-grid > :first-child {
    min-height: 62dvh;
    flex-shrink: 0;
    border-right: none;
    border-bottom: 1px solid var(--border-subtle);
  }
  .hud-pane {
    height: auto;
    overflow-y: visible;
  }
}
</style>
