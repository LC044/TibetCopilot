import { onMounted, onUnmounted, ref } from 'vue'

export function useWakeLock() {
  const wakeLockActive = ref(false)
  let sentinel: any = null

  async function requestLock() {
    try {
      if ('wakeLock' in navigator) {
        sentinel = await (navigator as any).wakeLock.request('screen')
        wakeLockActive.value = true
        sentinel.addEventListener('release', () => {
          wakeLockActive.value = false
        })
      }
    } catch {
      wakeLockActive.value = false
    }
  }

  function onVisibilityChange() {
    if (document.visibilityState === 'visible') {
      requestLock()
    }
  }

  onMounted(() => {
    requestLock()
    document.addEventListener('visibilitychange', onVisibilityChange)
  })

  onUnmounted(() => {
    document.removeEventListener('visibilitychange', onVisibilityChange)
    if (sentinel) {
      sentinel.release().catch(() => {})
    }
  })

  return { wakeLockActive, requestLock }
}
