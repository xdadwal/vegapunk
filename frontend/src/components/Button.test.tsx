import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { Check } from 'lucide-react'

import { Button } from './Button'
import { Icon } from './Icon'

describe('Button', () => {
  it('is a plain button that forwards clicks', async () => {
    const onClick = vi.fn()
    render(<Button onClick={onClick}>Save details</Button>)
    await userEvent.click(screen.getByRole('button', { name: 'Save details' }))
    expect(onClick).toHaveBeenCalledOnce()
    expect(screen.getByRole('button')).toHaveAttribute('type', 'button')
  })

  it('is disabled and busy while loading', async () => {
    const onClick = vi.fn()
    render(
      <Button loading onClick={onClick}>
        Saving…
      </Button>,
    )
    const button = screen.getByRole('button', { name: /Saving/ })
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute('aria-busy', 'true')
    await userEvent.click(button)
    expect(onClick).not.toHaveBeenCalled()
  })

  it('applies the variant and size classes', () => {
    render(
      <Button variant="primary" size="sm">
        Go
      </Button>,
    )
    expect(screen.getByRole('button')).toHaveClass('vp-btn', 'vp-btn-primary', 'vp-btn-sm')
  })

  it('has a quiet variant for secondary header links', () => {
    render(<Button variant="quiet">History</Button>)
    expect(screen.getByRole('button')).toHaveClass('vp-btn-quiet')
  })

  it('shows the spinner in place of a leading icon while loading', () => {
    const { container } = render(
      <Button loading>
        <Icon icon={Check} />
        Saving…
      </Button>,
    )
    expect(container.querySelectorAll('svg')).toHaveLength(1)
    expect(container.querySelector('.vp-spinner')).toBeInTheDocument()
  })
})
