import { createContext, useContext } from 'react'

import type { DisplaySettings } from './types'

type Display = { settings: DisplaySettings | undefined; reload: () => void }

/** The display settings the app's frame loaded, and a way to load them again after a change. */
export const DisplayContext = createContext<Display>({ settings: undefined, reload: () => {} })

export function useDisplay(): Display {
  return useContext(DisplayContext)
}
