import { onMounted, onUnmounted, reactive, ref } from 'vue'

export interface MilestoneItem {
  id: number
  route_order: number
  name: string
  category: string
  section_name: string
  altitude_m: number
  dist_to_lhasa_km: number
  winter_ice_risk: 'low' | 'medium' | 'high' | 'extreme'
  driving_tips: string
  cultural_story: string
  photo_spot_hint: string
  direct_dist_km: number
}

export interface SnapshotViewItem {
  camera_slot: string
  data_url: string
  captured_at?: string
  used_onset_latch?: boolean
}

export interface CapsuleMediaItem {
  camera_slot: string
  captured_at: string
  image_path: string
  thumb_data_url: string
  vlm_summary: string
}

export interface MemoryCapsuleItem {
  id: number
  trip_day: number
  created_at: string
  source_mode: string
  section_name: string
  nearest_milestone: string
  altitude_m: number
  user_raw_text: string
  ai_reflection: string
  mood_or_health_tag: string
  tags: string
  voice_clip_path: string
  media: CapsuleMediaItem[]
}

export interface DailyChronicleItem {
  trip_day: number
  trip_date: string
  route_span: string
  max_altitude_m: number
  capsule_count: number
  summary_text: string
  refined_by_cloud: number
}

export interface CompanionMemoryItem {
  category: string
  mem_key: string
  content: string
  origin_day: number
}

export interface RecallBadgeItem {
  label: string
  day: number
  detail: string
}

export interface MouthVowels {
  aa: number
  ih: number
  ou: number
  ee: number
  oh: number
}

export type PersonalityId =
  | 'lively_cute'
  | 'gentle_healing'
  | 'witty_roast'
  | 'calm_veteran'
  | 'moss_scifi'

export interface PreflightItem {
  id: string
  name: string
  status: 'ready' | 'degraded' | 'missing'
  badge: string
  detail: string
  fix_hint: string
  short_gap: string
}

export interface PreflightReport {
  ready_count: number
  total_count: number
  all_ready: boolean
  gaps: string[]
  items: PreflightItem[]
  spoken_brief: string
  phone_gps_guide: {
    lan_ip: string
    port: number
    gpslogger_url: string
    mdns_url: string
    traccar_url: string
  }
}

interface QueuedAudioItem {
  buffer: ArrayBuffer
  turnId: string
  sentenceIndex: number
  text: string
  isSentenceTail: boolean
  voiceStyle: string
}

export function useCopilotWs() {
  const connected = ref(false)
  const copilotStatus = ref<'idle' | 'listening' | 'thinking' | 'speaking'>('idle')
  const avatarEmotion = ref<'happy' | 'excited' | 'care' | 'warn' | 'thinking' | 'calm'>('happy')
  const networkTier = ref<'L1' | 'L2' | 'L3'>('L1')
  const rttMs = ref(65)
  const quietRemainingMin = ref(0)
  const activeBrain = ref('ready')
  const activeTts = ref('ready')
  const avatarModelId = ref<string>(
    (typeof localStorage !== 'undefined' && localStorage.getItem('tibet_copilot_live2d')) || 'hiyori',
  )
  const personalityPreset = ref<PersonalityId>('lively_cute')
  const voicePreset = ref<'xiaoyi' | 'xiaoxiao' | 'xiaoni' | 'yunxi' | 'yunjian' | 'moss'>('xiaoyi')
  const autoMossHazard = ref(false)
  const mossTakeoverActive = ref(false)
  const pendingGesture = ref<{ kind: 'greeting' | 'special'; seq: number } | null>(null)
  const toolActionBadge = ref<string>('')
  let gestureSeq = 0
  let toolBadgeTimer = 0

  const subtitle = ref('哈喽！我是小豆，今天陪你开捷途旅行者勇闯川藏南线 G318！路上的风景和碎碎念随时喊我记下来~')
  const userTranscript = ref('')
  const recallBadge = ref<RecallBadgeItem | null>(null)

  const mouthOpen = ref(0)
  const mouthSmile = ref(0.35)
  const mouthVowels = reactive<MouthVowels>({
    aa: 0,
    ih: 0,
    ou: 0,
    ee: 0,
    oh: 0,
  })

  const telemetry = reactive({
    lat: 30.0508,
    lng: 101.9625,
    altitude_m: 2560,
    speed_kmh: 52,
    heading_deg: 275,
    satellites: 16,
    continuous_driving_min: 0,
    trip_day: 1,
    simulated: true,
    gps_source: 'mock_g318' as 'phone_push' | 'usb_serial' | 'mock_g318',
    phone_device: '',
    phone_push_age_sec: -1,
    scenario_name: 'zheduoshan',
    forced_network_tier: null as string | null,
  })

  const preflight = ref<PreflightReport | null>(null)
  const voiceprint = reactive({
    enrolled: false,
    enabled: false,
    sample_count: 0,
    threshold: 0.38,
    engine_ready: false,
    gtcrn_denoiser_ready: false,
    ten_vad_ready: false,
  })

  const blackboard = reactive({
    trip_id: '202701_xian_lhasa_g318',
    trip_day: 1,
    local_time: '12:00',
    cognitive_load: 'low' as 'low' | 'medium' | 'high',
    yaw_change_2min_deg: 0,
    persona_stance: 'chill_banter' as 'chill_banter' | 'shared_awe' | 'focused_buddy',
    available_cameras: ['front', 'left', 'right'] as string[],
    prefetched_brief: '',
  })

  const capabilities = reactive({
    local_ollama_qwen35: false,
    local_sherpa_asr: false,
    local_silero_vad: false,
    local_sherpa_tts: false,
    live_uvc_cameras: [] as string[],
  })

  const climb30m = ref(0)
  const routeContext = reactive({
    current_section: '康定-新都桥(G318)',
    dist_to_lhasa_km: 1825,
    nearest: null as MilestoneItem | null,
    ahead: [] as MilestoneItem[],
    nearest_gas: null as any,
    nearest_hospital: null as any,
  })

  const altitudeHistory = ref<Array<{ time: string; altitude_m: number; speed_kmh: number }>>([])
  const scenarios = ref<Record<string, string>>({})
  const latestSnapshot = ref<{
    data_url: string
    filename: string
    altitude_m: number
    milestone_name: string
    size_kb: number
    camera_slot?: string
    used_onset_latch?: boolean
    all_views?: SnapshotViewItem[]
  } | null>(null)

  const capsules = ref<MemoryCapsuleItem[]>([])
  const chronicles = ref<DailyChronicleItem[]>([])
  const companionMemories = ref<CompanionMemoryItem[]>([])
  const aiSpeakingOrTail = ref(false)

  let ws: WebSocket | null = null
  let reconnectTimer: number | null = null
  let audioCtx: AudioContext | null = null
  let analyser: AnalyserNode | null = null
  let masterGain: GainNode | null = null
  let directDestGain: GainNode | null = null
  let streamDest: MediaStreamAudioDestinationNode | null = null
  let aecAudioEl: HTMLAudioElement | null = null
  let aecPcTx: RTCPeerConnection | null = null
  let aecPcRx: RTCPeerConnection | null = null
  let aecBridgeReady = false
  let aiTailTimer = 0
  let mossInputNode: AudioNode | null = null
  let currentSource: AudioBufferSourceNode | null = null
  const audioQueue: QueuedAudioItem[] = []
  let isPlayingQueue = false
  let activeTurnId = ''
  let abortedTurnId = ''
  let lastChimedTurnId = ''
  let rafId = 0

  function markAiSpeakingActive() {
    if (aiTailTimer) {
      clearTimeout(aiTailTimer)
      aiTailTimer = 0
    }
    aiSpeakingOrTail.value = true
  }

  function scheduleAiSpeakingTailEnd(delayMs: number) {
    if (aiTailTimer) clearTimeout(aiTailTimer)
    aiTailTimer = window.setTimeout(() => {
      aiTailTimer = 0
      if (!isPlayingQueue) {
        aiSpeakingOrTail.value = false
      }
    }, delayMs)
  }

  function boostOpusSdpQuality(sdp: string): string {
    return sdp.replace(/a=fmtp:(\d+)\s+([^\r\n]+)/g, (line, pt, params) => {
      if (!/minptime=/i.test(params)) return line
      let next = params
      if (!/maxaveragebitrate=/i.test(next)) next += ';maxaveragebitrate=128000'
      if (!/usedtx=/i.test(next)) next += ';usedtx=0'
      return `a=fmtp:${pt} ${next}`
    })
  }

  function tryActivateAecAudioElement() {
    if (!aecAudioEl || !audioCtx || !directDestGain) return
    if (!aecAudioEl.srcObject) return
    aecAudioEl
      .play()
      .then(() => {
        if (!aecAudioEl || aecAudioEl.paused || !audioCtx || !directDestGain) return
        aecBridgeReady = true
        // 已成功切入 HTMLAudioElement / WebRTC AEC 参考流，静音 AudioContext 直出通路避免双声叠加
        directDestGain.gain.setValueAtTime(0, audioCtx.currentTime)
      })
      .catch(() => {
        // 首次手势解锁前保持 AudioContext 直出兜底，绝不丢声
        aecBridgeReady = false
        if (directDestGain && audioCtx) {
          directDestGain.gain.setValueAtTime(1.0, audioCtx.currentTime)
        }
      })
  }

  async function setupBrowserAecOutputBridge() {
    if (!audioCtx || !masterGain || typeof document === 'undefined') return
    try {
      streamDest = audioCtx.createMediaStreamDestination()
      masterGain.connect(streamDest)

      const el = document.createElement('audio')
      el.autoplay = true
      el.setAttribute('playsinline', 'true')
      el.setAttribute('webkit-playsinline', 'true')
      el.setAttribute('aria-hidden', 'true')
      el.style.display = 'none'
      document.body.appendChild(el)
      aecAudioEl = el

      // 修复 Chromium Bug #687574：将 WebAudio 合成总线经页内 127.0.0.1 零网络离线 RTCPeerConnection 环回送入 <audio>，
      // 使浏览器底层 C++ WebRTC AEC3 回声消除器拿到精确的 TTS 参考信号，从源头抵消平板扬声器外放串音！
      if (typeof RTCPeerConnection !== 'undefined') {
        const pc1 = new RTCPeerConnection({ iceServers: [] })
        const pc2 = new RTCPeerConnection({ iceServers: [] })
        aecPcTx = pc1
        aecPcRx = pc2

        let settled = false
        const fallbackTimer = window.setTimeout(() => {
          if (settled || !aecAudioEl || !streamDest) return
          settled = true
          try {
            pc1.close()
            pc2.close()
          } catch {}
          aecPcTx = null
          aecPcRx = null
          aecAudioEl.srcObject = streamDest.stream
          tryActivateAecAudioElement()
        }, 1400)

        pc1.onicecandidate = (e) => {
          if (e.candidate) pc2.addIceCandidate(e.candidate).catch(() => {})
        }
        pc2.onicecandidate = (e) => {
          if (e.candidate) pc1.addIceCandidate(e.candidate).catch(() => {})
        }
        pc2.ontrack = (ev) => {
          if (!aecAudioEl) return
          const rxStream = ev.streams?.[0] || new MediaStream([ev.track])
          aecAudioEl.srcObject = rxStream
          tryActivateAecAudioElement()
        }
        pc2.oniceconnectionstatechange = () => {
          const st = pc2.iceConnectionState
          if (st === 'connected' || st === 'completed') {
            settled = true
            clearTimeout(fallbackTimer)
            tryActivateAecAudioElement()
          }
        }

        for (const track of streamDest.stream.getAudioTracks()) {
          pc1.addTrack(track, streamDest.stream)
        }
        const offer = await pc1.createOffer()
        await pc1.setLocalDescription({ type: 'offer', sdp: boostOpusSdpQuality(offer.sdp || '') })
        await pc2.setRemoteDescription(pc1.localDescription!)
        const answer = await pc2.createAnswer()
        await pc2.setLocalDescription({ type: 'answer', sdp: boostOpusSdpQuality(answer.sdp || '') })
        await pc1.setRemoteDescription(pc2.localDescription!)
      } else {
        aecAudioEl.srcObject = streamDest.stream
        tryActivateAecAudioElement()
      }
    } catch {
      if (aecAudioEl && streamDest) {
        aecAudioEl.srcObject = streamDest.stream
        tryActivateAecAudioElement()
      }
    }
  }

  function ensureAudioContext() {
    if (!audioCtx) {
      const Ctx = window.AudioContext || (window as any).webkitAudioContext
      audioCtx = new Ctx()
      analyser = audioCtx.createAnalyser()
      analyser.fftSize = 512
      analyser.smoothingTimeConstant = 0.58
      masterGain = audioCtx.createGain()
      masterGain.gain.value = 1.0
      directDestGain = audioCtx.createGain()
      directDestGain.gain.value = 1.0
      analyser.connect(masterGain)
      masterGain.connect(directDestGain)
      directDestGain.connect(audioCtx.destination)

      // 构建《流浪地球》MOSS 550W 机载量子舱声学滤波总线 (115Hz高通 + 2.35kHz金属清晰度激励 + 13.5ms极短钛合金舱体反射谐振)
      const hp = audioCtx.createBiquadFilter()
      hp.type = 'highpass'
      hp.frequency.value = 115
      hp.Q.value = 0.72

      const presence = audioCtx.createBiquadFilter()
      presence.type = 'peaking'
      presence.frequency.value = 2350
      presence.Q.value = 1.15
      presence.gain.value = 3.6

      const dryGain = audioCtx.createGain()
      dryGain.gain.value = 0.88

      const combDelay = audioCtx.createDelay(0.1)
      combDelay.delayTime.value = 0.0135
      const combFeedback = audioCtx.createGain()
      combFeedback.gain.value = 0.17
      const wetGain = audioCtx.createGain()
      wetGain.gain.value = 0.22

      hp.connect(presence)
      presence.connect(dryGain)
      dryGain.connect(analyser)

      presence.connect(combDelay)
      combDelay.connect(combFeedback)
      combFeedback.connect(combDelay)
      combDelay.connect(wetGain)
      wetGain.connect(analyser)

      mossInputNode = hp
      startLipSyncLoop()
      void setupBrowserAecOutputBridge()
    }
    if (audioCtx.state === 'suspended') {
      audioCtx.resume().catch(() => {})
    }
    if (!aecBridgeReady || (aecAudioEl && aecAudioEl.paused)) {
      tryActivateAecAudioElement()
    }
  }

  function playMossTelemetryChime() {
    if (!audioCtx || !analyser) return
    try {
      const now = audioCtx.currentTime
      const osc = audioCtx.createOscillator()
      const gain = audioCtx.createGain()
      osc.type = 'sine'
      osc.frequency.setValueAtTime(740, now)
      osc.frequency.setValueAtTime(1110, now + 0.045)

      gain.gain.setValueAtTime(0.001, now)
      gain.gain.linearRampToValueAtTime(0.055, now + 0.012)
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.115)

      osc.connect(gain)
      gain.connect(analyser)
      osc.start(now)
      osc.stop(now + 0.12)
    } catch {}
  }

  function startLipSyncLoop() {
    const bins = new Uint8Array(256)
    const tick = () => {
      if (analyser && isPlayingQueue) {
        analyser.getByteFrequencyData(bins)
        // 三频段共振峰提取 (适配 44.1/48kHz WebAudio -> VRM 五元音 aa/ih/ou/ee/oh 0ms 驱动)
        let f1Sum = 0 // ~180-750Hz 第一共振峰 (开口度: aa / oh)
        let f2LowSum = 0 // ~840-1850Hz 中频圆唇/后元音 (ou / oh / aa)
        let f2HighSum = 0 // ~1950-4200Hz 高频展唇/前元音 (ee / ih)
        for (let i = 2; i <= 8; i++) f1Sum += bins[i]
        for (let i = 9; i <= 20; i++) f2LowSum += bins[i]
        for (let i = 21; i <= 45; i++) f2HighSum += bins[i]

        const eLow = f1Sum / (7 * 255)
        const eMid = f2LowSum / (12 * 255)
        const eHigh = f2HighSum / (25 * 255)
        const energy = eLow * 0.5 + eMid * 0.32 + eHigh * 0.18
        const targetOpen = Math.min(1, Math.max(0, (energy - 0.035) * 3.0))
        mouthOpen.value = mouthOpen.value * 0.32 + targetOpen * 0.68

        if (targetOpen > 0.04) {
          const tAa = Math.min(1, Math.max(0, (eLow * 1.15 + eMid * 0.45 - 0.06) * 2.4))
          const tOh = Math.min(1, Math.max(0, (eLow * 0.9 + eMid * 0.85 - eHigh * 0.4 - 0.08) * 1.85))
          const tOu = Math.min(1, Math.max(0, (eLow * 0.75 - eMid * 0.25 - eHigh * 0.5 - 0.05) * 1.9))
          const tEe = Math.min(1, Math.max(0, (eMid * 0.55 + eHigh * 1.35 - 0.05) * 2.3))
          const tIh = Math.min(1, Math.max(0, (eHigh * 1.55 - eLow * 0.2 - 0.04) * 2.2))

          // 归一化抑制过曝，防止多个元音同时拉满导致嘴部网格拉伸过度
          const totalWeight = tAa + tOh + tOu + tEe + tIh + 0.001
          const norm = totalWeight > 1.25 ? 1.25 / totalWeight : 1.0

          mouthVowels.aa = mouthVowels.aa * 0.34 + tAa * norm * 0.66
          mouthVowels.oh = mouthVowels.oh * 0.38 + tOh * norm * 0.62
          mouthVowels.ou = mouthVowels.ou * 0.4 + tOu * norm * 0.6
          mouthVowels.ee = mouthVowels.ee * 0.36 + tEe * norm * 0.64
          mouthVowels.ih = mouthVowels.ih * 0.36 + tIh * norm * 0.64
        } else {
          mouthVowels.aa *= 0.55
          mouthVowels.oh *= 0.55
          mouthVowels.ou *= 0.55
          mouthVowels.ee *= 0.55
          mouthVowels.ih *= 0.55
        }
      } else {
        mouthOpen.value = mouthOpen.value * 0.62
        if (mouthOpen.value < 0.01) mouthOpen.value = 0
        mouthVowels.aa = mouthVowels.aa > 0.01 ? mouthVowels.aa * 0.6 : 0
        mouthVowels.oh = mouthVowels.oh > 0.01 ? mouthVowels.oh * 0.6 : 0
        mouthVowels.ou = mouthVowels.ou > 0.01 ? mouthVowels.ou * 0.6 : 0
        mouthVowels.ee = mouthVowels.ee > 0.01 ? mouthVowels.ee * 0.6 : 0
        mouthVowels.ih = mouthVowels.ih > 0.01 ? mouthVowels.ih * 0.6 : 0
      }
      rafId = requestAnimationFrame(tick)
    }
    rafId = requestAnimationFrame(tick)
  }

  function setAudioDucked(ducked: boolean) {
    if (!audioCtx || !masterGain) return
    try {
      // -26dB (0.05) 极速增益调制：纯扬声器回声在 60ms 内等比衰减 95%，而真实主驾人声保持不变
      const target = ducked ? 0.05 : 1.0
      const tc = ducked ? 0.012 : 0.022
      masterGain.gain.cancelScheduledValues(audioCtx.currentTime)
      masterGain.gain.setTargetAtTime(target, audioCtx.currentTime, tc)
    } catch {}
  }

  function stopAudioImmediately() {
    setAudioDucked(false)
    // 同步瞬时静音 WebRTC 环回 <audio> 元素，确保打断延迟 <15ms (无视 30ms Jitter Buffer 残余)
    if (aecAudioEl) {
      aecAudioEl.muted = true
    }
    if (activeTurnId) {
      abortedTurnId = activeTurnId
    } else if (audioQueue.length > 0) {
      abortedTurnId = audioQueue[0].turnId
    }
    audioQueue.length = 0
    if (currentSource) {
      try {
        currentSource.onended = null
        currentSource.stop()
        currentSource.disconnect()
      } catch {}
      currentSource = null
    }
    isPlayingQueue = false
    scheduleAiSpeakingTailEnd(180)
    if (copilotStatus.value === 'speaking') {
      copilotStatus.value = 'idle'
    }
    mouthOpen.value = 0
    mouthVowels.aa = 0
    mouthVowels.ih = 0
    mouthVowels.ou = 0
    mouthVowels.ee = 0
    mouthVowels.oh = 0
  }

  function sendSentenceAck(turnId: string, sentenceIndex: number, text: string) {
    if (!turnId || turnId === abortedTurnId) return
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(
        JSON.stringify({
          type: 'sentence_ack',
          turn_id: turnId,
          sentence_index: sentenceIndex,
          spoken_text: text,
        }),
      )
    }
  }

  async function enqueueBase64Audio(
    b64: string,
    turnId: string,
    sentenceIndex: number,
    text: string,
    isSentenceTail: boolean,
    voiceStyle = 'xiaoyi',
  ) {
    // 已被主驾开口打断的旧轮次，严禁任何在途残余分片重新入队发声！
    if (turnId && turnId === abortedTurnId) return
    if (turnId) activeTurnId = turnId
    ensureAudioContext()
    const binStr = atob(b64)
    const bytes = new Uint8Array(binStr.length)
    for (let i = 0; i < binStr.length; i++) {
      bytes[i] = binStr.charCodeAt(i)
    }
    audioQueue.push({
      buffer: bytes.buffer,
      turnId,
      sentenceIndex,
      text,
      isSentenceTail,
      voiceStyle,
    })
    if (!isPlayingQueue) {
      drainAudioQueue()
    }
  }

  async function drainAudioQueue() {
    if (!audioCtx || !analyser) return
    if (aecAudioEl) {
      aecAudioEl.muted = false
      if (!aecBridgeReady || aecAudioEl.paused) {
        tryActivateAecAudioElement()
      }
    }
    isPlayingQueue = true
    markAiSpeakingActive()
    copilotStatus.value = 'speaking'

    while (audioQueue.length > 0) {
      const item = audioQueue.shift()!
      try {
        markAiSpeakingActive()
        if (item.voiceStyle === 'moss' && item.sentenceIndex === 0 && item.turnId !== lastChimedTurnId) {
          lastChimedTurnId = item.turnId
          playMossTelemetryChime()
        }
        const audioBuffer = await audioCtx.decodeAudioData(item.buffer.slice(0))
        let finishedNormally = false
        await new Promise<void>((resolve) => {
          if (!audioCtx || !analyser) return resolve()
          const src = audioCtx.createBufferSource()
          src.buffer = audioBuffer
          const destNode = item.voiceStyle === 'moss' && mossInputNode ? mossInputNode : analyser
          src.connect(destNode)
          currentSource = src
          src.onended = () => {
            if (currentSource === src) {
              currentSource = null
              finishedNormally = true
            }
            resolve()
          }
          src.start(0)
        })
        if (finishedNormally && item.isSentenceTail) {
          sendSentenceAck(item.turnId, item.sentenceIndex, item.text)
        }
      } catch {
        // 忽略损坏分片
      }
    }

    isPlayingQueue = false
    // 保留 680ms 房间混响与声学飞行尾音保护窗，防止最后半个字在空气中的残响被 VAD 当作新提问上传
    scheduleAiSpeakingTailEnd(680)
    mossTakeoverActive.value = false
    if (copilotStatus.value === 'speaking') {
      copilotStatus.value = 'idle'
    }
  }

  function applyMemoryOverview(ov: any) {
    if (!ov) return
    if (ov.trip_day) blackboard.trip_day = ov.trip_day
    if (Array.isArray(ov.capsules)) capsules.value = ov.capsules
    if (Array.isArray(ov.chronicles)) chronicles.value = ov.chronicles
    if (Array.isArray(ov.companion_memories)) companionMemories.value = ov.companion_memories
    if (typeof ov.prefetched_brief === 'string') blackboard.prefetched_brief = ov.prefetched_brief
  }

  async function refreshMemoryOverview() {
    try {
      const r = await fetch('/api/agent/memory')
      if (r.ok) {
        const data = await r.json()
        applyMemoryOverview(data)
      }
    } catch {}
  }

  function connect() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const wsUrl = `${proto}//${location.host}/ws/hud`
    ws = new WebSocket(wsUrl)

    ws.onopen = () => {
      connected.value = true
    }

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data)
        handleMessage(msg)
      } catch {}
    }

    ws.onclose = () => {
      connected.value = false
      reconnectTimer = window.setTimeout(connect, 1800)
    }
  }

  function handleMessage(msg: any) {
    switch (msg.type) {
      case 'telemetry_tick': {
        if (!isPlayingQueue) {
          copilotStatus.value = msg.copilot_status || 'idle'
        }
        networkTier.value = msg.network_tier || 'L1'
        rttMs.value = msg.rtt_ms ?? 65
        quietRemainingMin.value = msg.quiet_remaining_min ?? 0
        if (msg.voice_preset) voicePreset.value = msg.voice_preset
        if (msg.personality) personalityPreset.value = msg.personality
        if (typeof msg.auto_moss_hazard === 'boolean') autoMossHazard.value = msg.auto_moss_hazard
        climb30m.value = msg.climb_30m ?? 0
        Object.assign(telemetry, msg.telemetry || {})
        Object.assign(routeContext, msg.route_context || {})
        Object.assign(blackboard, msg.blackboard || {})
        Object.assign(capabilities, msg.capabilities || {})
        if (msg.preflight) preflight.value = msg.preflight
        if (msg.voiceprint) Object.assign(voiceprint, msg.voiceprint)
        altitudeHistory.value = msg.altitude_history || []
        scenarios.value = msg.scenarios || {}
        break
      }
      case 'voiceprint_sync': {
        if (msg.voiceprint) Object.assign(voiceprint, msg.voiceprint)
        break
      }
      case 'memory_sync': {
        applyMemoryOverview(msg.overview)
        break
      }
      case 'capsule_created': {
        const cap = msg.capsule as MemoryCapsuleItem
        if (cap && cap.id) {
          const idx = capsules.value.findIndex((c) => c.id === cap.id)
          if (idx >= 0) {
            capsules.value[idx] = cap
          } else {
            capsules.value.unshift(cap)
            if (capsules.value.length > 15) capsules.value.pop()
          }
        }
        break
      }
      case 'memory_recall_badge': {
        recallBadge.value = msg.badge || null
        break
      }
      case 'cockpit_control': {
        const notes: string[] = []
        if (msg.avatar_id) {
          avatarModelId.value = msg.avatar_id
          try {
            localStorage.setItem('tibet_copilot_live2d', msg.avatar_id)
          } catch {}
          notes.push(`形象➔${msg.avatar_label || msg.avatar_id}`)
        }
        if (msg.voice_preset) {
          voicePreset.value = msg.voice_preset
          if (msg.voice_label) notes.push(`音色➔${msg.voice_label}`)
        }
        if (msg.personality) {
          personalityPreset.value = msg.personality
          if (msg.personality_label) notes.push(`性格➔${msg.personality_label}`)
        }
        if (typeof msg.auto_moss_hazard === 'boolean' && !msg.avatar_id) {
          autoMossHazard.value = msg.auto_moss_hazard
          notes.push(`险段MOSS➔${msg.auto_moss_hazard ? '开' : '关'}`)
        } else if (typeof msg.auto_moss_hazard === 'boolean') {
          autoMossHazard.value = msg.auto_moss_hazard
        }
        if (msg.gesture === 'greeting' || msg.gesture === 'special') {
          gestureSeq += 1
          pendingGesture.value = { kind: msg.gesture, seq: gestureSeq }
          if (notes.length === 0) notes.push('触发互动动作')
        }
        if (notes.length > 0) {
          toolActionBadge.value = `🛠️ AI工具执行: ${notes.join(' · ')}`
          if (toolBadgeTimer) clearTimeout(toolBadgeTimer)
          toolBadgeTimer = window.setTimeout(() => {
            toolActionBadge.value = ''
          }, 9000)
        }
        break
      }
      case 'interrupt': {
        stopAudioImmediately()
        copilotStatus.value = 'listening'
        break
      }
      case 'status': {
        if (!isPlayingQueue) {
          copilotStatus.value = msg.copilot_status || 'idle'
        }
        if (msg.copilot_status === 'thinking') {
          avatarEmotion.value = 'thinking'
        }
        break
      }
      case 'user_transcript': {
        userTranscript.value = msg.text || ''
        break
      }
      case 'avatar_emotion': {
        avatarEmotion.value = msg.emotion || 'happy'
        activeBrain.value = msg.brain_provider || ''
        if (msg.network_tier) networkTier.value = msg.network_tier
        mouthSmile.value = msg.emotion === 'warn' ? -0.15 : msg.emotion === 'care' ? 0.1 : 0.42
        break
      }
      case 'assistant_sentence': {
        if (msg.turn_id && msg.turn_id === abortedTurnId) break
        if (msg.turn_id) activeTurnId = msg.turn_id
        subtitle.value = msg.text || ''
        activeBrain.value = msg.brain_provider || activeBrain.value
        if (msg.persona_stance) blackboard.persona_stance = msg.persona_stance
        if (typeof msg.moss_takeover === 'boolean') mossTakeoverActive.value = msg.moss_takeover
        break
      }
      case 'audio_chunk': {
        activeTts.value = msg.tts_provider || ''
        if (typeof msg.moss_takeover === 'boolean') mossTakeoverActive.value = msg.moss_takeover
        if (msg.audio_b64) {
          enqueueBase64Audio(
            msg.audio_b64,
            msg.turn_id || '',
            msg.sentence_index ?? 0,
            msg.text || '',
            Boolean(msg.is_sentence_tail),
            msg.voice_style || voicePreset.value,
          )
        }
        break
      }
      case 'window_snapshot': {
        latestSnapshot.value = {
          data_url: msg.data_url,
          filename: msg.filename,
          altitude_m: msg.altitude_m,
          milestone_name: msg.milestone_name,
          size_kb: msg.size_kb,
          camera_slot: msg.camera_slot,
          used_onset_latch: msg.used_onset_latch,
          all_views: msg.all_views,
        }
        break
      }
      case 'turn_complete': {
        if (!isPlayingQueue) {
          copilotStatus.value = 'idle'
        }
        break
      }
    }
  }

  function notifySpeechOnset() {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'speech_onset' }))
    } else {
      fetch('/api/speech/onset', { method: 'POST' }).catch(() => {})
    }
  }

  function sendUserText(text: string, capturePhoto = false, cameraSlots?: string[]) {
    ensureAudioContext()
    stopAudioImmediately()
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(
        JSON.stringify({
          type: 'user_text',
          text,
          capture_photo: capturePhoto,
          camera_slots: cameraSlots,
        }),
      )
    } else {
      fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, capture_photo: capturePhoto, camera_slots: cameraSlots }),
      }).catch(() => {})
    }
  }

  function sendInterrupt() {
    ensureAudioContext()
    stopAudioImmediately()
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'interrupt' }))
    } else {
      fetch('/api/interrupt', { method: 'POST' }).catch(() => {})
    }
  }

  onMounted(() => {
    connect()
    refreshMemoryOverview()
  })

  onUnmounted(() => {
    if (reconnectTimer) clearTimeout(reconnectTimer)
    if (aiTailTimer) clearTimeout(aiTailTimer)
    if (rafId) cancelAnimationFrame(rafId)
    if (ws) ws.close()
    stopAudioImmediately()
    try {
      aecPcTx?.close()
      aecPcRx?.close()
    } catch {}
    if (aecAudioEl?.parentNode) {
      aecAudioEl.parentNode.removeChild(aecAudioEl)
    }
  })

  return {
    connected,
    copilotStatus,
    aiSpeakingOrTail,
    avatarEmotion,
    networkTier,
    rttMs,
    quietRemainingMin,
    activeBrain,
    activeTts,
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
    mouthSmile,
    mouthVowels,
    telemetry,
    preflight,
    voiceprint,
    blackboard,
    capabilities,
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
  }
}
