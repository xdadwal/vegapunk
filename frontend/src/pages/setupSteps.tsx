import { Steps } from '../components/Steps'

const LABELS = ['Create the admin account', 'Connect an AI provider', 'Open the overview']
const DETAILS = [undefined, 'Optional: monitoring works without one.', 'Vegapunk reads this host on its own.']

/** Where the person is in setup: the account, then the AI provider, then the app. */
export function SetupSteps({ at }: { at: 0 | 1 }) {
  return (
    <Steps
      label="Setup steps"
      steps={LABELS.map((label, i) => ({
        label,
        detail: DETAILS[i],
        state: i < at ? 'done' : i === at ? 'current' : 'upcoming',
      }))}
    />
  )
}
