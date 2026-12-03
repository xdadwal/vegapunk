import { render, screen } from '@testing-library/react'

import { EmptyState } from './EmptyState'

describe('EmptyState', () => {
  it('is a plain, unannounced state by default, with a level-2 title', () => {
    const { container } = render(<EmptyState title="No containers yet">Docker reports none.</EmptyState>)
    expect(screen.getByRole('heading', { level: 2, name: 'No containers yet' })).toHaveClass('vp-empty-title')
    expect(container.firstChild).toHaveClass('vp-empty', 'vp-empty-empty')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('announces a load error', () => {
    render(<EmptyState kind="error" title="Couldn't load containers" />)
    expect(screen.getByRole('alert')).toHaveClass('vp-empty-error')
  })

  it('is compact for no results, with the title at the level asked for and both actions', () => {
    const { container } = render(
      <EmptyState
        kind="no-results"
        compact
        headingLevel={3}
        title="No containers match"
        action={<button>Reset</button>}
        secondaryAction={<a href="/docs">Docs</a>}
      />,
    )
    expect(container.firstChild).toHaveClass('vp-empty-no-results', 'vp-empty-compact')
    expect(screen.getByRole('heading', { level: 3 })).toBeInTheDocument()
    expect(container.querySelector('svg')).toHaveAttribute('width', '20')
    expect(screen.getByRole('button', { name: 'Reset' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Docs' })).toBeInTheDocument()
  })
})
