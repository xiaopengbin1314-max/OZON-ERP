import { reactive } from 'vue'

export type ToastType = 'success' | 'error' | 'info' | 'warning'

interface ToastItem {
  id: number
  text: string
  type: ToastType
}

export const toastStore = reactive<{ list: ToastItem[] }>({ list: [] })

let seq = 0

function remove(id: number) {
  const index = toastStore.list.findIndex((item) => item.id === id)
  if (index >= 0) toastStore.list.splice(index, 1)
}

export function toast(text: string, type: ToastType = 'info') {
  const id = ++seq
  toastStore.list.push({ id, text, type })
  setTimeout(() => remove(id), 3200)
}
