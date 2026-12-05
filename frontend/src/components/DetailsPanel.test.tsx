import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { DetailsPanel } from './DetailsPanel'

describe('DetailsPanel', () => {
  it('is a named aside of labelled rows, with a dash for a missing value', () => {
    render(
      <DetailsPanel
        title="Chat details"
        sections={[
          {
            title: 'Model',
            items: [
              { label: 'Model', value: 'glm-5.3', mono: true },
              { label: 'Thinking', value: null },
            ],
          },
        ]}
        footer="Answers from the last 7 days."
      />,
    )
    const panel = screen.getByRole('complementary', { name: 'Chat details' })
    expect(panel).toHaveTextContent('Model')
    expect(screen.getByText('glm-5.3')).toHaveClass('vp-mono')
    expect(screen.getByText('Thinking').nextElementSibling).toHaveTextContent('—')
    expect(screen.getByText('Answers from the last 7 days.')).toBeVisible()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('draws a meter that says its value, colours it by how full it is, and marks a threshold', () => {
    const { container, rerender } = render(
      <DetailsPanel
        sections={[
          { title: 'Context', meter: { label: 'Used', value: 16, max: 64, mark: 54.4, display: '16 of 64 tokens' } },
        ]}
      />,
    )
    const meter = screen.getByRole('meter', { name: 'Used' })
    expect(meter).toHaveAttribute('aria-valuetext', '16 of 64 tokens')
    expect(container.querySelector('.vp-meter-fill')).toHaveClass('vp-meter-brand')
    expect(container.querySelector('.vp-meter-fill')).toHaveStyle({ width: '25%' })
    expect(container.querySelector('.vp-panel-mark')).toHaveStyle({ left: '85%' })
    rerender(
      <DetailsPanel sections={[{ title: 'Context', meter: { label: 'Used', value: 60, max: 64, display: 'x' } }]} />,
    )
    expect(container.querySelector('.vp-meter-fill')).toHaveClass('vp-meter-danger')
  })

  it('closes with a button that says what it closes', async () => {
    const onClose = vi.fn()
    render(<DetailsPanel title="Chat details" sections={[]} onClose={onClose} />)
    await userEvent.click(screen.getByRole('button', { name: 'Close chat details' }))
    expect(onClose).toHaveBeenCalled()
  })
})
