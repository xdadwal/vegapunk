import { Bot, Boxes, CircleAlert, Gauge, PanelLeftClose, PanelLeftOpen, Server } from 'lucide-react'
import type { ReactNode } from 'react'
import { NavLink } from 'react-router'

import { cx } from './cx'
import { Icon } from './Icon'
import { useShell } from './shell-context'

/** The wordmark, the main areas, and the account menu pinned to the bottom. */
export function SideNav({ account, openFindings = 0 }: { account: ReactNode; openFindings?: number }) {
  const shell = useShell()
  const collapsed = shell?.collapsed ?? false
  // Collapsed, the names are hidden but still read by screen readers; a tooltip shows them.
  const tip = (label: string) => (collapsed ? label : undefined)
  return (
    <nav className="vp-sidenav" aria-label="Main">
      <div className="vp-sidenav-brand">
        <span className="vp-wordmark">Vegapunk</span>
        {shell && (
          <button
            type="button"
            className="vp-btn vp-btn-ghost shell-toggle"
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            onClick={shell.toggleCollapsed}
          >
            <Icon icon={collapsed ? PanelLeftOpen : PanelLeftClose} size={20} />
          </button>
        )}
      </div>
      <div className="vp-sidenav-body">
        <div className="vp-sidenav-section">
          <ul className="vp-sidenav-list">
            <li>
              <NavLink
                to="/"
                end
                title={tip('Overview')}
                className={({ isActive }) => cx('vp-sidenav-item', isActive && 'vp-sidenav-item-on')}
                onClick={() => shell?.close()}
              >
                <Icon icon={Gauge} />
                <span className="vp-sidenav-label">Overview</span>
              </NavLink>
            </li>
            <li>
              <NavLink
                to="/agent"
                title={tip('Agent')}
                className={({ isActive }) => cx('vp-sidenav-item', isActive && 'vp-sidenav-item-on')}
                onClick={() => shell?.close()}
              >
                <Icon icon={Bot} />
                <span className="vp-sidenav-label">Agent</span>
              </NavLink>
            </li>
            <li>
              <NavLink
                to="/hosts/local"
                title={tip('Host')}
                className={({ isActive }) => cx('vp-sidenav-item', isActive && 'vp-sidenav-item-on')}
                onClick={() => shell?.close()}
              >
                <Icon icon={Server} />
                <span className="vp-sidenav-label">Host</span>
              </NavLink>
            </li>
            <li>
              <NavLink
                to="/containers"
                title={tip('Containers')}
                className={({ isActive }) => cx('vp-sidenav-item', isActive && 'vp-sidenav-item-on')}
                onClick={() => shell?.close()}
              >
                <Icon icon={Boxes} />
                <span className="vp-sidenav-label">Containers</span>
              </NavLink>
            </li>
            <li>
              <NavLink
                to="/findings"
                title={tip('Findings')}
                className={({ isActive }) => cx('vp-sidenav-item', isActive && 'vp-sidenav-item-on')}
                onClick={() => shell?.close()}
              >
                <Icon icon={CircleAlert} />
                <span className="vp-sidenav-label">Findings</span>
                {openFindings > 0 && (
                  <>
                    <span className="vp-sidenav-count" aria-hidden="true">
                      {openFindings}
                    </span>
                    <span className="vp-sr-only">, {openFindings} open</span>
                  </>
                )}
              </NavLink>
            </li>
          </ul>
        </div>
      </div>
      <div className="vp-sidenav-account sidenav-account">
        <div className="sidenav-account-menu">{account}</div>
        <span className="vp-mono sidenav-version">v{__APP_VERSION__}</span>
      </div>
    </nav>
  )
}
