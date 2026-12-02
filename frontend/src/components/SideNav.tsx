import { Bot, Boxes, CircleAlert, FileText, Gauge, Server } from 'lucide-react'
import type { ReactNode } from 'react'
import { NavLink } from 'react-router'

import { cx } from './cx'
import { Icon } from './Icon'
import { useShell } from './shell-context'

/** The wordmark, the main areas, and the account menu pinned to the bottom. */
export function SideNav({ account, openFindings = 0 }: { account: ReactNode; openFindings?: number }) {
  const shell = useShell()
  return (
    <nav className="vp-sidenav" aria-label="Main">
      <div className="vp-sidenav-brand">
        <span className="vp-wordmark">Vegapunk</span>
      </div>
      <div className="vp-sidenav-body">
        <div className="vp-sidenav-section">
          <ul className="vp-sidenav-list">
            <li>
              <NavLink
                to="/"
                end
                className={({ isActive }) => cx('vp-sidenav-item', isActive && 'vp-sidenav-item-on')}
                onClick={() => shell?.close()}
              >
                <Icon icon={Gauge} />
                <span className="vp-sidenav-label">Overview</span>
              </NavLink>
            </li>
            <li>
              <NavLink
                to="/hosts/local"
                className={({ isActive }) => cx('vp-sidenav-item', isActive && 'vp-sidenav-item-on')}
                onClick={() => shell?.close()}
              >
                <Icon icon={Server} />
                <span className="vp-sidenav-label">Host</span>
              </NavLink>
            </li>
            <li>
              <NavLink
                to="/agent"
                className={({ isActive }) => cx('vp-sidenav-item', isActive && 'vp-sidenav-item-on')}
                onClick={() => shell?.close()}
              >
                <Icon icon={Bot} />
                <span className="vp-sidenav-label">Agent</span>
              </NavLink>
            </li>
            <li>
              <NavLink
                to="/containers"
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
                className={({ isActive }) => cx('vp-sidenav-item', isActive && 'vp-sidenav-item-on')}
                onClick={() => shell?.close()}
              >
                <Icon icon={CircleAlert} />
                <span className="vp-sidenav-label">Findings</span>
                {openFindings > 0 && (
                  <>
                    <span className="vp-tab-count" aria-hidden="true">
                      {openFindings}
                    </span>
                    <span className="vp-sr-only">, {openFindings} open</span>
                  </>
                )}
              </NavLink>
            </li>
            <li>
              <NavLink
                to="/prompts"
                className={({ isActive }) => cx('vp-sidenav-item', isActive && 'vp-sidenav-item-on')}
                onClick={() => shell?.close()}
              >
                <Icon icon={FileText} />
                <span className="vp-sidenav-label">Prompts</span>
              </NavLink>
            </li>
          </ul>
        </div>
      </div>
      <div className="vp-sidenav-account">{account}</div>
    </nav>
  )
}
