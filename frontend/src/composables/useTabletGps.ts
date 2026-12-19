/**
 * 平板本机硬件北斗/GPS 直采直推模块 (专为内置五模卫星芯片的华为 MatePad Pro 10.8" MRR-W29 定制)：
 * - 双通道极速锁星：启动瞬间先并发一次低延迟融合定位 (室内1秒秒出真实坐标)，同时挂载 enableHighAccuracy 硬件北斗/GPS 持续追踪；
 * - 驻车保活心跳：当车辆在红绿灯、垭口观景台或桌面静止不动时，每 15 秒保活上报一次最新有效坐标，防止 watchPosition 静止不回调导致回退仿真；
 * - 支持 URL `?autogps=1` 免触屏自动激活，以及 USB `adb reverse` (http://localhost:8018) / 局域网 HTTPS (:8443)；
 * - 严格遵守 AGENTS.md 零弹窗红线：权限提示或室内弱星仅在顶栏胶囊内温和指示。
 */
import { onMounted, onUnmounted, ref } from 'vue'

interface LastFixPayload {
  lat: number
  lng: number
  alt: number
  spd?: number
  hdg?: number
  accuracy: number
}

export function useTabletGps() {
  const tabletGpsActive = ref(false)
  const tabletGpsNote = ref('')
  const lastAccuracyM = ref<number | null>(null)

  let watchId: number | null = null
  let noteTimer = 0
  let keepaliveTimer = 0
  let lastPositionAt = 0
  let lastFix: LastFixPayload | null = null

  function setNote(msg: string, autoClearMs = 0) {
    tabletGpsNote.value = msg
    if (noteTimer) clearTimeout(noteTimer)
    if (autoClearMs > 0) {
      noteTimer = window.setTimeout(() => {
        if (tabletGpsNote.value === msg) tabletGpsNote.value = ''
      }, autoClearMs)
    }
  }

  async function pushFix(payload: LastFixPayload, isKeepalive = false) {
    try {
      await fetch('/api/gps/push', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          lat: payload.lat,
          lng: payload.lng,
          alt: payload.alt,
          // 静止保活心跳时车速归零
          spd: isKeepalive ? 0 : payload.spd,
          hdg: payload.hdg,
          device: 'MatePad_MRR_W29',
        }),
      })
    } catch {}
  }

  function handlePosition(pos: GeolocationPosition, sourceTag: 'gnss' | 'fast') {
    const c = pos.coords
    const acc = Math.round(c.accuracy || 0)
    // 如果已经有更高精度的硬件卫星锁星，不被低精度网络初定位覆盖
    if (sourceTag === 'fast' && lastFix && lastFix.accuracy <= acc) {
      return
    }
    lastAccuracyM.value = acc
    const hasAlt = c.altitude !== null && !Number.isNaN(c.altitude) && Math.abs(c.altitude) > 1
    setNote(hasAlt ? `真GPS (±${acc}m · ${Math.round(c.altitude!)}m)` : `真GPS (±${acc}m)`)

    lastPositionAt = Date.now()
    lastFix = {
      lat: c.latitude,
      lng: c.longitude,
      alt: hasAlt ? c.altitude! : 0,
      // HTML5 Geolocation 的 c.speed 单位为 m/s，后端 /api/gps/push 默认按 m/s 转 km/h
      spd: c.speed !== null && !Number.isNaN(c.speed) && c.speed >= 0 ? c.speed : undefined,
      hdg: c.heading !== null && !Number.isNaN(c.heading) && c.heading >= 0 ? c.heading : undefined,
      accuracy: acc,
    }
    void pushFix(lastFix, false)
  }

  function stopTabletGps() {
    if (watchId !== null && typeof navigator !== 'undefined' && navigator.geolocation) {
      try {
        navigator.geolocation.clearWatch(watchId)
      } catch {}
      watchId = null
    }
    if (keepaliveTimer) {
      clearInterval(keepaliveTimer)
      keepaliveTimer = 0
    }
    tabletGpsActive.value = false
  }

  function startTabletGps() {
    if (tabletGpsActive.value) return

    if (typeof window !== 'undefined' && !window.isSecureContext) {
      setNote('需通过 https://:8443 或 USB localhost 打开以启用平板GPS', 4500)
      return
    }

    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setNote('当前浏览器不支持 Geolocation 接口', 3200)
      return
    }

    tabletGpsActive.value = true
    setNote('平板搜星定位中...')

    // 1) 室内/冷启动秒级初定位 (融合定位缓存)
    navigator.geolocation.getCurrentPosition(
      (pos) => handlePosition(pos, 'fast'),
      () => {},
      {
        enableHighAccuracy: false,
        maximumAge: 120000,
        timeout: 6000,
      },
    )

    // 2) 硬件五模北斗/GPS 持续高精度追踪
    watchId = navigator.geolocation.watchPosition(
      (pos) => handlePosition(pos, 'gnss'),
      (err) => {
        if (err.code === 1) {
          stopTabletGps()
          setNote('请在平板浏览器弹窗点“允许”定位权限', 5000)
        } else if (!lastFix) {
          if (err.code === 3) {
            setNote('室内卫星遮挡，继续搜星中(靠窗更快)...')
          } else {
            setNote('正在唤醒平板定位服务...')
          }
        }
      },
      {
        enableHighAccuracy: true,
        maximumAge: 4000,
        timeout: 20000,
      },
    )

    // 3) 驻车/桌面静止 15s 保活心跳
    keepaliveTimer = window.setInterval(() => {
      if (tabletGpsActive.value && lastFix && Date.now() - lastPositionAt >= 12000 && (lastFix.spd ?? 0) < 0.55) {
        void pushFix(lastFix, true)
      }
    }, 15000)
  }

  function toggleTabletGps() {
    if (tabletGpsActive.value) {
      stopTabletGps()
      setNote('已关闭本机GPS采集', 2200)
      return
    }
    startTabletGps()
  }

  onMounted(() => {
    if (typeof window !== 'undefined') {
      const params = new URLSearchParams(window.location.search)
      if (params.get('autogps') === '1') {
        startTabletGps()
      }
    }
  })

  onUnmounted(() => {
    if (noteTimer) clearTimeout(noteTimer)
    stopTabletGps()
  })

  return {
    tabletGpsActive,
    tabletGpsNote,
    lastAccuracyM,
    startTabletGps,
    toggleTabletGps,
  }
}
