import { RefreshCw } from 'lucide-react'
import { Link, useNavigate } from 'react-router'

import { Icon } from '../components/Icon'
import { AiProviderForm } from '../components/AiProviderForm'
import { Button } from '../components/Button'
import { EmptyState } from '../components/EmptyState'
import { Skeleton } from '../components/Skeleton'
import { errorText } from '../format'
import type { AiSettings } from '../types'
import { usePolling } from '../usePolling'
import { SetupSteps } from './setupSteps'
import './auth.css'

/** Setup step 2, shown once after the account is created. The same form lives in Settings. */
export default function SetupAi() {
  const navigate = useNavigate()
  const { data, error, loading, reload } = usePolling<AiSettings>('/settings/ai', { intervalMs: 60_000 })

  return (
    <div className="page-center">
      <main id="main" className="auth auth-setup">
        <div className="auth-head">
          <span className="vp-wordmark">Vegapunk</span>
          <h1 className="auth-title">Connect an AI provider</h1>
          <p className="auth-lead">
            The agent chat runs on your own API key. Vegapunk sends the provider only your questions and the logs and
            metrics the agent reads, with secrets redacted.
          </p>
        </div>
        <SetupSteps at={1} />
        {loading ? (
          <Skeleton variant="text" lines={4} label="Loading settings" />
        ) : !data ? (
          <EmptyState
            kind="error"
            title="Couldn't load settings"
            action={
              <Button onClick={() => void reload()}>
                <Icon icon={RefreshCw} />
                Try again
              </Button>
            }
          >
            {errorText(error?.detail, 'Your saved settings are not affected.')}
          </EmptyState>
        ) : (
          <div className="vp-card auth-form">
            <AiProviderForm
              initial={data}
              submitLabel="Save and continue"
              onSaved={() => navigate('/')}
              secondaryAction={
                <Link className="vp-btn vp-btn-ghost" to="/">
                  Skip, use Vegapunk without the agent
                </Link>
              }
            />
          </div>
        )}
      </main>
    </div>
  )
}
