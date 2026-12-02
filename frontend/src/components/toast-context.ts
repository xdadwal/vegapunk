import { createContext, useContext } from 'react'

export type Tone = 'info' | 'success' | 'warning' | 'danger'

export type ToastOptions = {
  tone?: Tone
  /** What happened and where, in the past tense: "Restarted web". */
  title: string
  /** Why, or what's next. */
  description?: string
  /** One follow-up at most; never the only way to do something. */
  action?: { label: string; onClick: () => void }
  /** ms before it closes; default 5000 for info and success, null (stays) for warning and danger. */
  duration?: number | null
  /** Reusing an id replaces that toast instead of adding another. */
  id?: string
  onDismiss?: () => void
}

export type ToastApi = { show: (options: ToastOptions) => string; dismiss: (id: string) => void }

export const ToastContext = createContext<ToastApi | null>(null)

/** Inside ToastProvider: show(options) returns an id; dismiss(id) closes it. */
export function useToast(): ToastApi {
  const api = useContext(ToastContext)
  if (!api) throw new Error('useToast needs a ToastProvider above it')
  return api
}
