import { render, screen } from '@testing-library/react'

import { Steps } from './Steps'

describe('Steps', () => {
  it('numbers the steps, marks the current one and says each state to screen readers', () => {
    render(
      <Steps
        label="Setup steps"
        steps={[
          { label: 'Create the admin account', state: 'done', detail: 'admin' },
          { label: 'Connect an AI provider', state: 'current' },
          { label: 'Open the overview' },
        ]}
      />,
    )
    const items = screen.getAllByRole('listitem')
    expect(screen.getByRole('list', { name: 'Setup steps' }).tagName).toBe('OL')
    expect(items[0]).toHaveTextContent('Done: Create the admin account')
    expect(items[0]).toHaveTextContent('admin')
    expect(items[1]).toHaveAttribute('aria-current', 'step')
    expect(items[1]).toHaveTextContent('Current step: Connect an AI provider')
    expect(items[2]).toHaveTextContent('3Not started: Open the overview')
    expect(items[2]).toHaveClass('vp-step-upcoming')
  })
})
