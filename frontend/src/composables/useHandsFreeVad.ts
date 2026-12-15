/**
 * 基于成熟开源 @ricky0123/vad-web (Open-LLM-VTuber 官方同款浏览器端 Silero-VAD v5 ONNX + WASM) 的全离线语音管线：
 * 1. 彻底废弃手写 RMS 音量阈值，100% 由本地打包的 Silero-VAD v5 神经网络输出声带概率 (0~1)，零公网 CDN 请求；
 * 2. 原生支持「平板自带远场麦克风」与「USB/蓝牙无线领夹麦」热插拔自动发现与一键无感切换 (监听 devicechange)；
 * 3. 两段式防误触打断 (Two-Stage Barge-in)：
 *    - onSpeechStart: 先将 AI 播放音量软压低至 16% (Soft Ducking) 并锁帧；
 *    - onVADMisfire: 短促颠簸/咳嗽/喇叭自动平滑恢复 100% 音量，不丢字；
 *    - onSpeechRealStart / onSpeechEnd: 未开声纹锁时 >250ms 秒打断；开启声纹锁时经后端 3D-Speaker 核验确认是主驾本人再打断（导航播报与放歌人声自动忽略并恢复音量）！
 * 4. 内置 4.5 秒主驾声纹一键采集上传 (跨平板麦/无线麦自适应质心融合)。
 */
import type { MicVAD as MicVADType } from '@ricky0123/vad-web'
import { onMounted, onUnmounted, ref } from 'vue'

function getGlobalVad(): { MicVAD: typeof MicVADType; utils: any } {
  const g = (window as any).vad
  if (!g || !g.MicVAD) {
    throw new Error('本地 /lib/vad_v2/bundle.min.js 未加载')
  }
  return g
}

export interface AudioInputItem {
  deviceId: string
  label: string
  isWirelessOrExternal: boolean
}

export interface VoiceprintInfo {
  enrolled: boolean
  enabled: boolean
  sample_count: number
  threshold: number
}

export interface HandsFreeVadOptions {
  onSpeechOnset: () => void
  onBargeIn: () => void
  onSoftDuck?: (ducked: boolean) => void
  isAiSpeaking?: () => boolean
  isAiThinking?: () => boolean
  isVoiceprintLockActive?: () => boolean
  onVoiceprintUpdated?: (vp: VoiceprintInfo) => void
  onFallbackDemo?: () => void
}

const EXTERNAL_MIC_RE = /(wireless|saramonic|枫笛|dji|rode|boya|hollyland|猛玛|lavalier|usb|headset|bluetooth|蓝牙|无线|领夹|外接)/i

function normalizeFarFieldFloat32(samples: Float32Array): Float32Array {
  let maxPeak = 0
  for (let i = 0; i < samples.length; i++) {
    const a = Math.abs(samples[i])
    if (a > maxPeak) maxPeak = a
  }
  // 极微弱环境底噪/残响 (<= 0.006) 不做暴力拉升，避免将 -44dBFS 残余回声放大喂给 ASR
  if (maxPeak <= 0.006 || maxPeak >= 0.48) return samples
  const gain = Math.min(3.6, 0.54 / maxPeak)
  const out = new Float32Array(samples.length)
  for (let i = 0; i < samples.length; i++) {
    out[i] = Math.max(-0.98, Math.min(0.98, samples[i] * gain))
  }
  return out
}

export function useHandsFreeVad(opts: HandsFreeVadOptions) {
  const handsFreeActive = ref(false)
  const manualRecording = ref(false)
  const isUserSpeaking = ref(false)
  const isTranscribing = ref(false)
  const isEnrollingVoiceprint = ref(false)
  const micVolume = ref(0)
  const speechProbability = ref(0)
  const micStatusNote = ref('')

  const audioInputs = ref<AudioInputItem[]>([])
  const selectedMicDeviceId = ref<string>(
    (typeof localStorage !== 'undefined' && localStorage.getItem('tibet_copilot_mic_id')) || '',
  )

  let micVad: MicVADType | null = null
  let activeStream: MediaStream | null = null
  let manualRecorderCtx: AudioContext | null = null
  let manualSource: MediaStreamAudioSourceNode | null = null
  let manualProc: ScriptProcessorNode | null = null
  let manualSink: GainNode | null = null
  let manualChunks: Float32Array[] = []
  let noteTimer = 0
  let enrollTimer = 0

  // 声学增益调制回声判别器状态 (Acoustic Gain-Modulation Echo Discriminator)：
  // 当平板最大音量外放有非线性残响漏过浏览器 WebRTC AEC3 时，通过 -26dB 瞬态扬声器压音探测麦克风能量是否随扬声器同步坍缩：
  // - 纯扬声器自回声：随扬声器 -26dB 同步衰减 >62%，判定为自回声并自适应记忆回声包络上限，零误打断、零循环泵音、零错误上传；
  // - 真实外部人声：独立于扬声器增益，压音期间能量与声带概率依然稳定保持 -> ~220ms 立即确认真人打断！
  const recentFrameRms: number[] = []
  let probeState: 'idle' | 'settling' | 'measuring' = 'idle'
  let probeFrameCount = 0
  let probePreDuckRms = 0
  let probeMeasureRmsSum = 0
  let probeMeasureProbSum = 0
  let probeConsecTriggerFrames = 0
  let learnedEchoCeilingRms = 0
  let segmentStartedDuringAi = false
  let segmentConfirmedHuman = false
  let humanConfirmedAtMs = 0
  let vadSegmentStartMs = 0
  let postAiContinuedVoicedFrames = 0

  function resetEchoProbeState(clearLearnedCeiling = false) {
    recentFrameRms.length = 0
    probeState = 'idle'
    probeFrameCount = 0
    probePreDuckRms = 0
    probeMeasureRmsSum = 0
    probeMeasureProbSum = 0
    probeConsecTriggerFrames = 0
    segmentStartedDuringAi = false
    segmentConfirmedHuman = false
    humanConfirmedAtMs = 0
    vadSegmentStartMs = 0
    postAiContinuedVoicedFrames = 0
    if (clearLearnedCeiling) {
      learnedEchoCeilingRms = 0
    }
  }

  function showGentleNote(msg: string, durationMs = 2800) {
    micStatusNote.value = msg
    if (noteTimer) clearTimeout(noteTimer)
    if (durationMs > 0) {
      noteTimer = window.setTimeout(() => {
        if (micStatusNote.value === msg) micStatusNote.value = ''
      }, durationMs)
    }
  }

  async function refreshAudioDevices() {
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.enumerateDevices) return
    try {
      const devs = await navigator.mediaDevices.enumerateDevices()
      const inputs = devs
        .filter((d) => d.kind === 'audioinput')
        .map((d, idx) => {
          const lbl = d.label || `麦克风设备 ${idx + 1}`
          return {
            deviceId: d.deviceId,
            label: lbl,
            isWirelessOrExternal: EXTERNAL_MIC_RE.test(lbl),
          }
        })
      audioInputs.value = inputs

      // 若之前保存的设备已拔出，自动回退默认麦克风（平板自带麦 / 系统默认无线麦）
      if (
        selectedMicDeviceId.value &&
        inputs.length > 0 &&
        !inputs.some((x) => x.deviceId === selectedMicDeviceId.value)
      ) {
        selectedMicDeviceId.value = ''
        if (handsFreeActive.value) {
          showGentleNote('外接麦已断开，已自动切回本机麦克风', 2800)
          await restartHandsFreeIfActive()
        }
      }
    } catch {}
  }

  async function openConfiguredMicStream(): Promise<MediaStream> {
    const chosen = audioInputs.value.find((d) => d.deviceId === selectedMicDeviceId.value)
    const isNearFieldExternal = Boolean(chosen?.isWirelessOrExternal)

    const audioConstraints: MediaTrackConstraints = {
      channelCount: 1,
      // 平板自带远场麦必须开启硬件 AEC 回声消除；近讲无线领夹麦距嘴仅10cm，保留回声抑制但关闭过度自动增益防爆音
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: !isNearFieldExternal,
    }
    if (selectedMicDeviceId.value) {
      audioConstraints.deviceId = { exact: selectedMicDeviceId.value }
    }

    try {
      const s = await navigator.mediaDevices.getUserMedia({ audio: audioConstraints })
      activeStream = s
      void refreshAudioDevices()
      return s
    } catch {
      // 若指定 deviceId 失效，静默降级为系统默认麦克风（严守零弹窗红线）
      selectedMicDeviceId.value = ''
      const s = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      })
      activeStream = s
      void refreshAudioDevices()
      return s
    }
  }

  async function uploadFloat32Utterance(samples16k: Float32Array) {
    if (samples16k.length < 3600) {
      opts.onSoftDuck?.(false)
      return
    }
    const normalized = normalizeFarFieldFloat32(samples16k)
    const { utils: vadUtils } = getGlobalVad()
    const wavAb = vadUtils.encodeWAV(normalized, 1, 16000, 1, 16)
    const wavBlob = new Blob([wavAb], { type: 'audio/wav' })
    const fd = new FormData()
    fd.append('file', wavBlob, 'utterance.wav')

    isTranscribing.value = true
    micStatusNote.value = '识别语音中...'
    try {
      const res = await fetch('/api/audio/transcribe', { method: 'POST', body: fd })
      const data = await res.json()
      if (data.ok) {
        micStatusNote.value = ''
      } else {
        // 若被后端 3D-Speaker 声纹锁判定为“导航女声 / 音乐歌手”或 TTS 自回声，平滑恢复 AI 原播报音量！
        opts.onSoftDuck?.(false)
        if (data.rejected_reason === 'voiceprint_mismatch') {
          showGentleNote('🛡️ 声纹锁已过滤非主驾人声(导航/音乐)', 2200)
        } else if (data.rejected_reason === 'tts_self_echo') {
          micStatusNote.value = ''
        } else if (!handsFreeActive.value) {
          showGentleNote('未捕捉到有效话语，可再说一次', 2200)
        } else {
          micStatusNote.value = ''
        }
      }
    } catch {
      opts.onSoftDuck?.(false)
      micStatusNote.value = ''
    } finally {
      isTranscribing.value = false
    }
  }

  async function startSileroMicVad(): Promise<boolean> {
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      opts.onFallbackDemo?.()
      return false
    }

    try {
      await destroySileroMicVad()
      const { MicVAD } = getGlobalVad()
      const globalOrt = (window as any).ort
      if (globalOrt?.env?.wasm) {
        globalOrt.env.wasm.numThreads = 1
        globalOrt.env.wasm.wasmPaths = '/lib/vad_v2/'
      }
      micVad = await MicVAD.new({
        model: 'v5',
        baseAssetPath: '/lib/vad_v2/',
        onnxWASMBasePath: '/lib/vad_v2/',
        processorType: 'auto',
        startOnLoad: true,
        // Silero-VAD v5 神经网络声带概率参数 (针对车内噪声与远近麦通配调优)
        positiveSpeechThreshold: 0.62,
        negativeSpeechThreshold: 0.42,
        minSpeechMs: 250, // AGENTS.md 红线：持续人声 >250ms 确认有效语音
        preSpeechPadMs: 300, // 预留 300ms 首字缓冲防吞字
        redemptionMs: 580, // 停顿 580ms 自然收句
        submitUserSpeechOnPause: false,
        ortConfig: (ort) => {
          ort.env.wasm.numThreads = 1
          ort.env.wasm.wasmPaths = '/lib/vad_v2/'
        },
        getStream: () => openConfiguredMicStream(),
        pauseStream: async (s) => {
          s.getTracks().forEach((t) => t.stop())
        },
        resumeStream: () => openConfiguredMicStream(),
        onFrameProcessed: (probs, frame) => {
          speechProbability.value = probs.isSpeech
          let sumSq = 0
          for (let i = 0; i < frame.length; i += 2) {
            sumSq += frame[i] * frame[i]
          }
          const rms = Math.sqrt(sumSq / Math.max(1, Math.ceil(frame.length / 2)))
          const aiSpeaking = Boolean(opts.isAiSpeaking?.())

          // AI 正在外放且尚未确认真人开口时，不让扬声器残响驱动麦克风绿圈闪烁
          if (aiSpeaking && !segmentConfirmedHuman) {
            micVolume.value *= 0.65
          } else {
            const visual = Math.min(1, probs.isSpeech * 0.65 + Math.min(1, rms * 10) * 0.35)
            micVolume.value = micVolume.value * 0.45 + visual * 0.55
          }

          if (aiSpeaking) {
            postAiContinuedVoicedFrames = 0
            if (probeState === 'idle') {
              recentFrameRms.push(rms)
              if (recentFrameRms.length > 3) recentFrameRms.shift()

              if (!segmentConfirmedHuman) {
                const echoFloor = Math.max(0.004, learnedEchoCeilingRms)
                if (probs.isSpeech >= 0.66 && rms > echoFloor) {
                  probeConsecTriggerFrames += 1
                  if (probeConsecTriggerFrames >= 3) {
                    probePreDuckRms =
                      recentFrameRms.reduce((acc, v) => acc + v, 0) / Math.max(1, recentFrameRms.length)
                    probeState = 'settling'
                    probeFrameCount = 0
                    probeMeasureRmsSum = 0
                    probeMeasureProbSum = 0
                    probeConsecTriggerFrames = 0
                    opts.onSoftDuck?.(true)
                  }
                } else {
                  probeConsecTriggerFrames = Math.max(0, probeConsecTriggerFrames - 1)
                }
              }
            } else if (probeState === 'settling') {
              // 等待 3 帧 (~96ms) 让 -26dB 扬声器衰减穿过音频缓冲与空气到达麦克风
              probeFrameCount += 1
              if (probeFrameCount >= 3) {
                probeState = 'measuring'
                probeFrameCount = 0
              }
            } else if (probeState === 'measuring') {
              probeMeasureRmsSum += rms
              probeMeasureProbSum += probs.isSpeech
              probeFrameCount += 1
              if (probeFrameCount >= 4) {
                const postRms = probeMeasureRmsSum / 4
                const postProb = probeMeasureProbSum / 4
                probeState = 'idle'
                opts.onSoftDuck?.(false)

                const persistedEnergy = postRms >= Math.max(0.0042, probePreDuckRms * 0.38)
                const persistedVoice = postProb >= 0.52
                if (persistedEnergy && persistedVoice) {
                  // 真人声源在扬声器压低 -26dB 后依然保持稳定能量与声带概率 -> 立即确认真人打断！
                  segmentConfirmedHuman = true
                  humanConfirmedAtMs = performance.now() - 260
                  isUserSpeaking.value = true
                  opts.onSpeechOnset()
                  const vpLocked = Boolean(opts.isVoiceprintLockActive?.())
                  if (!vpLocked) {
                    opts.onBargeIn()
                  } else {
                    opts.onSoftDuck?.(true)
                  }
                } else {
                  // 能量随扬声器压音同步坍缩 -> 100% 确认为平板自身扬声器回声！记忆该音量下回声包络上限避免反复探测
                  learnedEchoCeilingRms = Math.min(
                    0.09,
                    Math.max(learnedEchoCeilingRms, probePreDuckRms * 1.48),
                  )
                  isUserSpeaking.value = false
                }
              }
            }
          } else {
            if (probeState !== 'idle') {
              probeState = 'idle'
              opts.onSoftDuck?.(false)
            }
            probeConsecTriggerFrames = 0
            recentFrameRms.push(rms)
            if (recentFrameRms.length > 3) recentFrameRms.shift()

            // 若语音段起于 AI 尾音窗末尾，但 AI 彻底播完后用户仍在连续说话 (>=192ms)，自动追认为真实用户接话
            if (segmentStartedDuringAi && !segmentConfirmedHuman) {
              if (probs.isSpeech >= 0.62 && rms >= 0.005) {
                postAiContinuedVoicedFrames += 1
                if (postAiContinuedVoicedFrames >= 6) {
                  segmentConfirmedHuman = true
                  humanConfirmedAtMs = performance.now() - 220
                  isUserSpeaking.value = true
                  opts.onSpeechOnset()
                }
              } else {
                postAiContinuedVoicedFrames = 0
              }
            }
          }
        },
        onSpeechStart: () => {
          vadSegmentStartMs = performance.now()
          if (opts.isAiSpeaking?.()) {
            // AI 外放期间暂不盲目置 listening 或打断，交由声学增益调制探针在 ~220ms 内鉴别真假人声
            segmentStartedDuringAi = true
            segmentConfirmedHuman = false
            postAiContinuedVoicedFrames = 0
          } else {
            segmentStartedDuringAi = false
            segmentConfirmedHuman = true
            humanConfirmedAtMs = vadSegmentStartMs
            isUserSpeaking.value = true
            opts.onSpeechOnset()
          }
        },
        onSpeechRealStart: () => {
          // 若 AI 尚在思考生成阶段（尚未外放发声）且用户持续说话 >=250ms，无回声风险，可直接取消旧生成
          const vpLocked = Boolean(opts.isVoiceprintLockActive?.())
          if (!vpLocked && !opts.isAiSpeaking?.() && opts.isAiThinking?.()) {
            opts.onBargeIn()
          }
        },
        onVADMisfire: () => {
          // 短于 250ms 的喇叭/颠簸/轻咳：自动恢复 AI 100% 播放音量，零打断零丢字！
          isUserSpeaking.value = false
          if (probeState === 'idle') {
            opts.onSoftDuck?.(false)
          }
          segmentStartedDuringAi = false
          segmentConfirmedHuman = false
        },
        onSpeechEnd: (audio16k) => {
          isUserSpeaking.value = false
          if (probeState !== 'idle') {
            probeState = 'idle'
            opts.onSoftDuck?.(false)
          }

          // 若该语音段发生在 AI 外放期间（或 680ms 尾音保护窗内）且从未通过真人判别，100% 为扬声器残响，直接本地丢弃绝不上传 ASR！
          if ((segmentStartedDuringAi || opts.isAiSpeaking?.()) && !segmentConfirmedHuman) {
            segmentStartedDuringAi = false
            opts.onSoftDuck?.(false)
            return
          }

          let cleanClip = audio16k
          if (segmentStartedDuringAi && segmentConfirmedHuman && humanConfirmedAtMs > vadSegmentStartMs + 350) {
            // 剥离真人开口打断前可能混入 VAD 缓冲区的 AI 旧播报残响，仅截取真人开口前 350ms 至句尾纯净片段
            const keepMs = Math.max(600, performance.now() - humanConfirmedAtMs + 350)
            const keepSamples = Math.min(audio16k.length, Math.round((keepMs / 1000) * 16000))
            cleanClip = audio16k.subarray(audio16k.length - keepSamples)
          }

          segmentStartedDuringAi = false
          segmentConfirmedHuman = false
          learnedEchoCeilingRms *= 0.92
          void uploadFloat32Utterance(cleanClip)
        },
      })
      return true
    } catch (err: any) {
      await destroySileroMicVad()
      const errName = String(err?.name || '')
      const errMsg = String(err?.message || err || '')
      if (errName === 'NotAllowedError' || errName === 'PermissionDeniedError' || /permission|denied/i.test(errMsg)) {
        showGentleNote('请在浏览器弹窗点“允许”使用麦克风', 3600)
      } else if (errName === 'NotFoundError' || /device/i.test(errMsg)) {
        showGentleNote('未检测到可用麦克风设备', 3400)
      } else {
        showGentleNote(`语音引擎初始化异常: ${errMsg.slice(0, 36)}`, 4200)
      }
      return false
    }
  }

  async function destroySileroMicVad() {
    isUserSpeaking.value = false
    micVolume.value = 0
    speechProbability.value = 0
    resetEchoProbeState(false)
    if (micVad) {
      try {
        await micVad.destroy()
      } catch {}
      micVad = null
    }
    if (activeStream) {
      activeStream.getTracks().forEach((t) => t.stop())
      activeStream = null
    }
  }

  async function toggleHandsFree() {
    if (handsFreeActive.value) {
      handsFreeActive.value = false
      opts.onSoftDuck?.(false)
      await destroySileroMicVad()
      showGentleNote('已关闭免提通话', 1800)
      return
    }
    if (manualRecording.value) {
      await stopManualRecording(false)
    }
    showGentleNote('正在加载离线 Silero-VAD v5 神经引擎...', 2000)
    const ok = await startSileroMicVad()
    if (!ok) return
    handsFreeActive.value = true
    showGentleNote('Silero-VAD v5 免提在线 · 开口即聊', 2400)
  }

  async function restartHandsFreeIfActive() {
    if (!handsFreeActive.value) return
    await startSileroMicVad()
  }

  async function selectMicDevice(deviceId: string) {
    selectedMicDeviceId.value = deviceId
    resetEchoProbeState(true)
    try {
      localStorage.setItem('tibet_copilot_mic_id', deviceId)
    } catch {}
    const label = audioInputs.value.find((x) => x.deviceId === deviceId)?.label || '系统默认麦克风'
    showGentleNote(`已切换收音设备: ${label}`, 2400)
    if (handsFreeActive.value) {
      await restartHandsFreeIfActive()
    }
  }

  async function teardownManualRecorder() {
    if (manualProc) {
      try {
        manualProc.onaudioprocess = null
        manualProc.disconnect()
      } catch {}
      manualProc = null
    }
    if (manualSource) {
      try {
        manualSource.disconnect()
      } catch {}
      manualSource = null
    }
    if (manualSink) {
      try {
        manualSink.disconnect()
      } catch {}
      manualSink = null
    }
    if (!handsFreeActive.value && activeStream) {
      activeStream.getTracks().forEach((t) => t.stop())
      activeStream = null
    }
    if (manualRecorderCtx) {
      try {
        await manualRecorderCtx.close()
      } catch {}
      manualRecorderCtx = null
    }
  }

  async function captureFixedOrManual16k(
    onComplete: (samples16k: Float32Array) => Promise<void>,
    autoStopMs = 0,
  ): Promise<boolean> {
    try {
      const s = await openConfiguredMicStream()
      const Ctx = window.AudioContext || (window as any).webkitAudioContext
      manualRecorderCtx = new Ctx()
      if (manualRecorderCtx.state === 'suspended') {
        await manualRecorderCtx.resume().catch(() => {})
      }
      manualSource = manualRecorderCtx.createMediaStreamSource(s)
      manualSink = manualRecorderCtx.createGain()
      manualSink.gain.value = 0
      manualSink.connect(manualRecorderCtx.destination)

      manualProc = manualRecorderCtx.createScriptProcessor(2048, 1, 1)
      manualChunks = []
      const ratio = manualRecorderCtx.sampleRate / 16000
      let acc = 0

      manualProc.onaudioprocess = (ev) => {
        const input = ev.inputBuffer.getChannelData(0)
        const out: number[] = []
        while (acc < input.length) {
          out.push(input[Math.min(input.length - 1, Math.floor(acc))])
          acc += ratio
        }
        acc -= input.length
        if (out.length > 0) {
          manualChunks.push(new Float32Array(out))
        }
      }

      manualSource.connect(manualProc)
      manualProc.connect(manualSink)

      if (autoStopMs > 0) {
        if (enrollTimer) clearTimeout(enrollTimer)
        enrollTimer = window.setTimeout(async () => {
          const merged = mergeChunks(manualChunks)
          manualChunks = []
          await teardownManualRecorder()
          await onComplete(merged)
        }, autoStopMs)
      }
      return true
    } catch {
      await teardownManualRecorder()
      showGentleNote('无法访问麦克风，请检查浏览器权限', 3000)
      return false
    }
  }

  function mergeChunks(chunks: Float32Array[]): Float32Array {
    const total = chunks.reduce((a, b) => a + b.length, 0)
    const out = new Float32Array(total)
    let off = 0
    for (const c of chunks) {
      out.set(c, off)
      off += c.length
    }
    return out
  }

  async function stopManualRecording(upload = true) {
    if (!manualRecording.value) return
    manualRecording.value = false
    const merged = mergeChunks(manualChunks)
    manualChunks = []
    await teardownManualRecorder()
    if (upload && merged.length > 3200) {
      await uploadFloat32Utterance(merged)
    }
  }

  async function toggleManualRecording() {
    if (manualRecording.value) {
      await stopManualRecording(true)
      return
    }
    if (handsFreeActive.value) {
      handsFreeActive.value = false
      await destroySileroMicVad()
    }
    opts.onSpeechOnset()
    if (opts.isAiSpeaking?.() || opts.isAiThinking?.()) {
      opts.onBargeIn()
    }
    const ok = await captureFixedOrManual16k(async () => {}, 0)
    if (ok) {
      manualRecording.value = true
      showGentleNote('录音中 · 说完再点一次发送', 6000)
    }
  }

  /**
   * 录制 4.2 秒主驾原声样本上传后端 3D-Speaker 建立/叠加声纹质心（支持平板麦与无线领夹麦叠加录入）
   */
  async function enrollDriverVoiceprint() {
    if (isEnrollingVoiceprint.value) return
    const wasHandsFree = handsFreeActive.value
    if (wasHandsFree) {
      handsFreeActive.value = false
      await destroySileroMicVad()
    }

    isEnrollingVoiceprint.value = true
    showGentleNote('🎙️ 请正常说一句话(4秒):“我是主驾，准备自驾三一八去拉萨”...', 4800)

    const ok = await captureFixedOrManual16k(async (samples16k) => {
      try {
        const normalized = normalizeFarFieldFloat32(samples16k)
        const { utils: vadUtils } = getGlobalVad()
        const wavAb = vadUtils.encodeWAV(normalized, 1, 16000, 1, 16)
        const fd = new FormData()
        fd.append('file', new Blob([wavAb], { type: 'audio/wav' }), 'enroll.wav')
        const res = await fetch('/api/audio/voiceprint/enroll', { method: 'POST', body: fd })
        const data = await res.json()
        if (data.ok && data.voiceprint) {
          opts.onVoiceprintUpdated?.(data.voiceprint)
          showGentleNote('✅ 主驾声纹已锁定！自动屏蔽车机音乐人声与导航女声', 3500)
        } else {
          showGentleNote('未录到足够清晰人声，请靠近麦克风重试一次', 3200)
        }
      } catch {
        showGentleNote('声纹注册失败，请稍后重试', 2600)
      } finally {
        isEnrollingVoiceprint.value = false
        if (wasHandsFree) {
          handsFreeActive.value = true
          await startSileroMicVad()
        }
      }
    }, 4200)

    if (!ok) {
      isEnrollingVoiceprint.value = false
    }
  }

  function handleDeviceChange() {
    void refreshAudioDevices()
  }

  onMounted(() => {
    void refreshAudioDevices()
    if (typeof navigator !== 'undefined' && navigator.mediaDevices?.addEventListener) {
      navigator.mediaDevices.addEventListener('devicechange', handleDeviceChange)
    }
  })

  onUnmounted(() => {
    if (typeof navigator !== 'undefined' && navigator.mediaDevices?.removeEventListener) {
      navigator.mediaDevices.removeEventListener('devicechange', handleDeviceChange)
    }
    if (noteTimer) clearTimeout(noteTimer)
    if (enrollTimer) clearTimeout(enrollTimer)
    void destroySileroMicVad()
    void teardownManualRecorder()
  })

  return {
    handsFreeActive,
    manualRecording,
    isUserSpeaking,
    isTranscribing,
    isEnrollingVoiceprint,
    micVolume,
    speechProbability,
    micStatusNote,
    audioInputs,
    selectedMicDeviceId,
    refreshAudioDevices,
    selectMicDevice,
    toggleHandsFree,
    toggleManualRecording,
    enrollDriverVoiceprint,
  }
}
