type CadoWindow = Window & { webkit?: { messageHandlers?: { cado?: { postMessage: (value: string) => void } } } }
export const isNative = () => !!(window as CadoWindow).webkit?.messageHandlers?.cado
export const nativeAction = (action: string) => (window as CadoWindow).webkit?.messageHandlers?.cado?.postMessage(action)

export function downloadText(name: string, text: string, type = 'text/plain') {
  if (isNative()) { nativeAction(`export:${JSON.stringify({name, text})}`); return }
  const url = URL.createObjectURL(new Blob([text], { type }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
