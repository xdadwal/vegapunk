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
    const { container } = render(<Skeleton lines={4} width={300} />)
    expect(container.querySelector('.vp-skeleton')).toHaveClass('vp-skel-col')
    const bones = container.querySelectorAll<HTMLElement>('.vp-skel-text .vp-bone')
    expect(bones).toHaveLength(4)
    expect(bones[0].style.width).toBe('300px')
    expect(bones[0].style.height).toBe('10px')
    expect(bones[3].style.width).toBe('60%')
    const one = render(<Skeleton lines={1} />)
    expect(one.container.querySelector<HTMLElement>('.vp-bone')!.style.width).toBe('100%')
  })

  it('draws as many host cards, service rows or blocks as asked', () => {
    const hosts = render(<Skeleton variant="host" count={3} />)
    expect(hosts.container.querySelectorAll('.vp-skeleton.vp-grid .vp-card.vp-skel-card')).toHaveLength(3)
    const card = hosts.container.querySelector('.vp-skel-card')!
    const sizes = (sel: string) =>
      Array.from(card.querySelectorAll<HTMLElement>(sel)).map((b) => `${b.style.width} ${b.style.height}`)
    expect(sizes('.vp-host-head .vp-skel-col .vp-bone')).toEqual(['96px 14px', '160px 10px'])
    expect(sizes(':scope > .vp-skel-col .vp-bone')).toEqual(['100% 10px', '100% 4px', '100% 10px', '100% 4px'])
    expect(sizes('.vp-host-foot .vp-bone')).toEqual(['72px 10px', '64px 10px'])
    const rows = render(<Skeleton variant="service" count={5} />)
    expect(rows.container.querySelectorAll('.vp-skeleton.vp-list .vp-service')).toHaveLength(5)
    expect(rows.container.querySelector('.vp-bone-right')).toBeNull()
    const blocks = render(<Skeleton variant="block" count={2} height={200} />)
    const block = blocks.container.querySelectorAll<HTMLElement>('.vp-bone-block')
    expect(block).toHaveLength(2)
    expect(block[0].style.height).toBe('200px')
  })
})
