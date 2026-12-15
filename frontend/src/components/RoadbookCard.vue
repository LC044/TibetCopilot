<script setup lang="ts">
import { computed } from 'vue'
import type { MilestoneItem } from '../composables/useCopilotWs'

const props = defineProps<{
  sectionName: string
  ahead: MilestoneItem[]
  nearestGas: any
  nearestHospital: any
  weatherBrief?: string
}>()

const primaryTarget = computed(() => props.ahead[0] || null)
const nextTarget = computed(() => props.ahead[1] || null)

function riskBadge(risk?: string) {
  switch (risk) {
    case 'extreme':
      return { label: '极高危暗冰/长下坡', cls: 'extreme' }
    case 'high':
      return { label: '暗冰高风险', cls: 'high' }
    case 'medium':
      return { label: '留意结冰/横风', cls: 'medium' }
    default:
      return { label: '路况平稳', cls: 'low' }
  }
}
</script>

<template>
  <div class="roadbook-card">
    <div class="rb-header">
      <span class="section-title">{{ sectionName }}</span>
      <span v-if="primaryTarget" class="risk-badge" :class="riskBadge(primaryTarget.winter_ice_risk).cls">
        {{ riskBadge(primaryTarget.winter_ice_risk).label }}
      </span>
    </div>

    <div v-if="primaryTarget" class="primary-milestone">
      <div class="pm-top">
        <div class="pm-title">
          <strong>{{ primaryTarget.name }}</strong>
          <span class="pm-alt">海拔 {{ primaryTarget.altitude_m }}m</span>
        </div>
        <div class="pm-dist tabular-nums">{{ primaryTarget.direct_dist_km }} <small>km</small></div>
      </div>
      <p class="pm-tips">{{ primaryTarget.driving_tips }}</p>
    </div>

    <div class="sub-footer">
      <span v-if="nextTarget" class="sub-item">
        下一站: {{ nextTarget.name }} ({{ nextTarget.direct_dist_km }}km)
      </span>
      <span v-if="nearestGas" class="sub-item gas">
        ⛽ {{ nearestGas.name }} ({{ nearestGas.direct_dist_km }}km)
      </span>
      <span v-if="weatherBrief" class="sub-item weather">
        🌤️ {{ weatherBrief }}
      </span>
    </div>
  </div>
</template>

<style scoped>
.roadbook-card {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  padding: 13px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.rb-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.section-title {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--accent-cyan);
}

.risk-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 99px;
}

.risk-badge.extreme {
  background: rgba(248, 113, 113, 0.22);
  color: #fca5a5;
  border: 1px solid rgba(248, 113, 113, 0.45);
}

.risk-badge.high {
  background: rgba(251, 191, 36, 0.18);
  color: #fde68a;
}

.risk-badge.medium {
  background: rgba(56, 189, 248, 0.14);
  color: #7dd3fc;
}

.risk-badge.low {
  background: rgba(52, 211, 153, 0.12);
  color: #6ee7b7;
}

.primary-milestone {
  background: var(--bg-panel-elevated);
  border-radius: 12px;
  padding: 10px 13px;
  border-left: 3px solid var(--accent-cyan);
}

.pm-top {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 8px;
}

.pm-title {
  font-size: 16px;
  color: #f8fafc;
}

.pm-alt {
  font-size: 12px;
  color: var(--text-secondary);
  margin-left: 8px;
}

.pm-dist {
  font-size: 21px;
  font-weight: 800;
  color: var(--accent-amber);
  white-space: nowrap;
}

.pm-dist small {
  font-size: 12px;
  font-weight: 500;
}

.pm-tips {
  margin-top: 4px;
  font-size: 12.5px;
  line-height: 1.45;
  color: #cbd5e1;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.sub-footer {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 11.5px;
  color: var(--text-secondary);
}

.sub-item.gas {
  color: #fcd34d;
}

.sub-item.weather {
  color: #7dd3fc;
  max-width: 100%;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
