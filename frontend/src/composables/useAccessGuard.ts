/**
 * 公网访问密码闸门（前端）：
 * - 服务端未配置 ACCESS_PASSWORD 时 /api/auth/status 返回 enabled=false，界面与本地开发完全一致、零打扰；
 * - 开启后，页面加载先查询登录态，未登录或会话过期（/ws/hud 以 4401 关闭）时弹出全屏密码输入闸门；
 * - 只需输入密码，登录成功后写入 HttpOnly Cookie 并整页刷新，让所有语音/遥测连接带上鉴权重新建立。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'

export function useAccessGuard() {
  const checking = ref(true)
  const enabled = ref(false)
  const authenticated = ref(true)
  const password = ref('')
  const error = ref('')
  const submitting = ref(false)

  const gateVisible = computed(() => !checking.value && enabled.value && !authenticated.value)

  async function checkStatus() {
    try {
      const res = await fetch('/api/auth/status', { cache: 'no-store' })
      if (!res.ok) return
      const data = await res.json()
      enabled.value = Boolean(data.enabled)
      authenticated.value = !data.enabled || Boolean(data.authenticated)
    } catch {
      // 网络暂不可达时不弹窗打断，由顶栏「重连中」状态自行提示
    } finally {
      checking.value = false
    }
  }

  async function submitPassword() {
    if (submitting.value) return
    const pw = password.value
    if (!pw) {
      error.value = '请输入访问密码'
      return
    }
    submitting.value = true
    error.value = ''
    try {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: pw }),
      })
      const data = await res.json().catch(() => ({}))
      if (res.ok && data.ok) {
        authenticated.value = true
        password.value = ''
        window.location.reload()
        return
      }
      error.value = String(data.detail || '密码不正确，请重试')
    } catch {
      error.value = '无法连接服务器，请稍后重试'
    } finally {
      submitting.value = false
    }
  }

  function onAuthRequired() {
    enabled.value = true
    authenticated.value = false
    error.value = ''
    password.value = ''
  }

  onMounted(() => {
    void checkStatus()
    window.addEventListener('tc-auth-required', onAuthRequired)
  })

  onUnmounted(() => {
    window.removeEventListener('tc-auth-required', onAuthRequired)
  })

  return {
    gateVisible,
    password,
    error,
    submitting,
    submitPassword,
    checkStatus,
  }
}