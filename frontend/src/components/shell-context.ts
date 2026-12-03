import { createContext, useContext } from 'react'

type Shell = {
  /** Closes the mobile drawer. */
  close: () => void
  /** The wide-screen sidebar is narrowed to icons. */
  collapsed: boolean
  toggleCollapsed: () => void
}

export const ShellContext = createContext<Shell | null>(null)

/** Lets navigation items close the mobile drawer and know whether the sidebar is collapsed.
 * Null outside an AppShell. */
export function useShell(): Shell | null {
  return useContext(ShellContext)
}
