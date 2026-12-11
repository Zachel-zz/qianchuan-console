import { useAuthStore } from '@/stores/auth'

export const permissionDirective = {
  mounted(el, binding) {
    const auth = useAuthStore()
    if (!auth.can(binding.value)) {
      el.parentNode?.removeChild(el)
    }
  },
}
