import { Outlet } from 'react-router'

import { useAuth } from '../auth/auth-context'
import { AccountMenu } from './AccountMenu'
import { AppShell } from './AppShell'
import { DisplayContext } from '../display-context'
import { setTimeZone } from '../format'
import type { DisplaySettings, FindingList } from '../types'
import { usePolling } from '../usePolling'
import { SideNav } from './SideNav'

/** The frame around every signed-in page. */
export function AppLayout() {
  const { state, signOut } = useAuth()
  const findings = usePolling<FindingList>('/findings?status=open')
  const display = usePolling<DisplaySettings>('/settings/display', { intervalMs: 60_000 })
  if (state.status !== 'signed-in') return null
  // Every time on every page is shown in one zone. It is set here, before any page renders,
  // and a change remounts the page so nothing keeps a time written in the old zone. If the
  // setting cannot be read, times are in UTC.
  const zone = setTimeZone(display.data?.effective ?? 'UTC')
  return (
    <AppShell
      nav={
        <SideNav
          openFindings={findings.data?.open_count ?? 0}
          account={<AccountMenu name={state.admin.display_name} onSignOut={() => void signOut()} />}
        />
      }
    >
      {!display.loading && (
        <DisplayContext.Provider value={{ settings: display.data, reload: () => void display.reload() }}>
          <Outlet key={zone} />
        </DisplayContext.Provider>
      )}
    </AppShell>
  )
}
