import { render, screen } from '@testing-library/react'

import { Skeleton } from './Skeleton'

describe('Skeleton', () => {
  it('marks the region busy, names it for screen readers and hides the shapes', () => {
    const { container } = render(<Skeleton label="Loading containers" />)
    const region = container.firstChild as HTMLElement
    expect(region).toHaveAttribute('aria-busy', 'true')
    expect(screen.getByText('Loading containers')).toHaveClass('vp-sr-only')
    expect(container.querySelector('.vp-bone')?.closest('[aria-hidden="true"]')).not.toBeNull()
  })

  it('draws text lines, the last one shorter', () => {
    const { container } = render(<Skeleton lines={4} />)
    const bones = container.querySelectorAll('.vp-skel-text .vp-bone')
    expect(bones).toHaveLength(4)
    expect((bones[3] as HTMLElement).style.width).toBe('60%')
  })

  it('draws as many host cards, service rows or blocks as asked', () => {
    const hosts = render(<Skeleton variant="host" count={3} />)
    expect(hosts.container.querySelectorAll('.vp-grid .vp-card.vp-skel-card')).toHaveLength(3)
    const rows = render(<Skeleton variant="service" count={5} />)
    expect(rows.container.querySelectorAll('.vp-list .vp-service')).toHaveLength(5)
    const blocks = render(<Skeleton variant="block" count={2} height={200} />)
    const block = blocks.container.querySelectorAll<HTMLElement>('.vp-bone-block')
    expect(block).toHaveLength(2)
    expect(block[0].style.height).toBe('200px')
  })
})
