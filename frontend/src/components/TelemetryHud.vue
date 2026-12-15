<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  altitudeM: number
  climb30m: number
  speedKmh: number
  drivingMin: number
  distToLhasaKm: number
  history: Array<{ time: string; altitude_m: number; speed_kmh: number }>
}>()

const hypoxiaAlert = computed(() => {
  if (props.altitudeM >= 4500) return { text: '极高海拔 · 慢呼吸防高反', cls: 'danger' }
  if (props.altitudeM >= 3600) return { text: '高海拔区 · 留意血氧', cls: 'warn' }
  return { text: '含氧舒适', cls: 'ok' }
})

const chartPath = computed(() => {
  const pts = props.history
  if (!pts || pts.length < 2) return { line: '', area: '' }
  const w = 360
  const h = 44
  const alts = pts.map((p) => p.altitude_m)
  const minA = Math.min(...alts) - 100
  const maxA = Math.max(...alts) + 100
  const span = Math.max(180, maxA - minA)

  const coords = pts.map((p, idx) => {
    const x = (idx / (pts.length - 1)) * w
    const y = h - ((p.altitude_m - minA) / span) * (h - 8) - 4
    return `${x.toFixed(1)},${y.toFixed(1)}`
  })
  const line = `M ${coords.join(' L ')}`
  const area = `${line} L ${w},${h} L 0,${h} Z`
  return { line, area }
})

const formattedDriving = computed(() => {
  const m = Math.round(props.drivingMin)
  const h = Math.floor(m / 60)
  const rem = m % 60
  return h > 0 ? `${h}h${rem}m` : `${rem}m`
})
</script>

<template>
  <div class="telemetry-card">
    <div class="alt-main">
      <div class="alt-block">
        <div class="label-row">
          <span class="card-label">实时海拔</span>
          <span class="hypoxia-tag" :class="hypoxiaAlert.cls">{{ hypoxiaAlert.text }}</span>
          <span v-if="climb30m > 40" class="climb-tag">↑{{ Math.round(climb30m) }}m</span>
        </div>
        <div class="alt-number tabular-nums">
          {{ Math.round(altitudeM).toLocaleString() }}<span class="unit">m</span>
        </div>
      </div>

      <div class="metrics-row tabular-nums">
        <div class="metric-item">
          <span class="m-label">车速</span>
          <span class="m-val">{{ Math.round(speedKmh) }}<small>km/h</small></span>
        </div>
        <div class="metric-divider"></div>
        <div class="metric-item">
          <span class="m-label">距拉萨</span>
          <span class="m-val">{{ Math.round(distToLhasaKm) }}<small>km</small></span>
        </div>
        <div class="metric-divider"></div>
        <div class="metric-item">
          <span class="m-label">已驾驶</span>
          <span class="m-val" :class="{ fatigue: drivingMin >= 90 }">{{ formattedDriving }}</span>
        </div>
      </div>
    </div>

    <svg v-if="chartPath.line" viewBox="0 0 360 44" class="alt-chart" preserveAspectRatio="none">
      <defs>
        <linearGradient id="altAreaGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#2dd4bf" stop-opacity="0.28" />
          <stop offset="100%" stop-color="#2dd4bf" stop-opacity="0.0" />
        </linearGradient>
      </defs>
      <path :d="chartPath.area" fill="url(#altAreaGrad)" />
      <path :d="chartPath.line" fill="none" stroke="#2dd4bf" stroke-width="2" />
    </svg>
  </div>
</template>

<style scoped>
.telemetry-card {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  padding: 13px 16px 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.alt-main {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.label-row {
  display: flex;
  align-items: center;
  gap: 7px;
}

.card-label {
  font-size: 12px;
  color: var(--text-secondary);
}

.climb-tag {
  font-size: 11px;
  color: var(--accent-blue);
}

.hypoxia-tag {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 99px;
}

.hypoxia-tag.ok {
  background: rgba(52, 211, 153, 0.12);
  color: var(--accent-emerald);
}

.hypoxia-tag.warn {
  background: rgba(251, 191, 36, 0.16);
  color: var(--accent-amber);
}

.hypoxia-tag.danger {
  background: rgba(248, 113, 113, 0.22);
  color: #fca5a5;
}

.alt-number {
  font-size: 40px;
  font-weight: 800;
  line-height: 1.08;
  color: #f8fafc;
  letter-spacing: -1px;
  margin-top: 2px;
}

.unit {
  font-size: 16px;
  font-weight: 600;
  color: var(--accent-cyan);
  margin-left: 3px;
}

.metrics-row {
  display: flex;
  align-items: center;
  gap: 14px;
  background: rgba(20, 28, 43, 0.65);
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  padding: 8px 14px;
}

.metric-item {
  display: flex;
  flex-direction: column;
}

.metric-divider {
  width: 1px;
  height: 24px;
  background: var(--border-subtle);
}

.m-label {
  font-size: 11px;
  color: var(--text-secondary);
}

.m-val {
  font-size: 18px;
  font-weight: 700;
  color: #f1f5f9;
  margin-top: 1px;
}

.m-val.fatigue {
  color: var(--accent-amber);
}

.m-val small {
  font-size: 11px;
  font-weight: 500;
  color: var(--text-secondary);
  margin-left: 2px;
}

.alt-chart {
  width: 100%;
  height: 36px;
}
</style>
