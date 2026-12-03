import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'

import { FilterBar, FilterCount } from './FilterBar'

function Harness() {
  const [query, setQuery] = useState('')
  return (
    <FilterBar
      active={query !== ''}
      onReset={() => setQuery('')}
      status={<FilterCount shown={query ? 1 : 3} total={3} />}
    >
      <label>
        Search
        <input value={query} onChange={(e) => setQuery(e.target.value)} />
      </label>
    </FilterBar>
  )
}

describe('FilterBar', () => {
  it('takes its own accessible name for Reset', () => {
    render(
      <FilterBar active onReset={() => {}} resetLabel="Reset search">
        <input aria-label="q" />
      </FilterBar>,
    )
    expect(screen.getByRole('button', { name: 'Reset search' })).toBeEnabled()
  })

  it('keeps Reset visible but disabled until something is filtered', async () => {
    render(<Harness />)
    const reset = screen.getByRole('button', { name: 'Reset search, filters and selection' })
    expect(reset).toBeDisabled()
    expect(reset).toHaveClass('vp-btn-ghost', 'vp-filterbar-reset')
    await userEvent.type(screen.getByLabelText('Search'), 'web')
    expect(reset).toBeEnabled()
  })

  it('clears everything and hands focus to the first field', async () => {
    render(<Harness />)
    await userEvent.type(screen.getByLabelText('Search'), 'web')
    expect(screen.getByText('Showing 1 of 3')).toHaveAttribute('aria-live', 'polite')
    await userEvent.click(screen.getByRole('button', { name: 'Reset search, filters and selection' }))
    expect(screen.getByLabelText('Search')).toHaveValue('')
    expect(screen.getByLabelText('Search')).toHaveFocus()
    expect(screen.queryByText(/Showing/)).not.toBeInTheDocument()
  })
})
