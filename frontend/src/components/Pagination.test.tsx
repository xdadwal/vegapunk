import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { Pagination } from './Pagination'

describe('Pagination', () => {
  it('is a labelled nav that shows the range and moves between pages', async () => {
    const user = userEvent.setup()
    const onPageChange = vi.fn()
    render(<Pagination pageSize={10} total={25} itemLabel="findings" onPageChange={onPageChange} />)
    const nav = screen.getByRole('navigation', { name: 'Pages' })
    expect(nav).toHaveClass('vp-pagination')
    expect(nav.querySelector('.vp-pagination-range')).toHaveTextContent('1–10 of 25 findings')
    expect(nav.querySelector('.vp-pagination-range')).toHaveAttribute('aria-live', 'polite')
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Next' }))
    expect(onPageChange).toHaveBeenCalledWith(1)
    expect(nav).toHaveTextContent('11–20 of 25')
  })

  it('moves focus to Previous when Next reaches the last page, and back', async () => {
    const user = userEvent.setup()
    render(<Pagination pageSize={10} total={15} />)
    await user.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Previous' })).toHaveFocus()
    await user.click(screen.getByRole('button', { name: 'Previous' }))
    expect(screen.getByRole('button', { name: 'Next' })).toHaveFocus()
  })

  it('keeps both buttons, disabled, for one page or none, and shows a single item plainly', () => {
    const { rerender } = render(<Pagination pageSize={10} total={1} />)
    expect(screen.getByRole('navigation')).toHaveTextContent('1 of 1')
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
    rerender(<Pagination pageSize={10} total={0} />)
    expect(screen.getByRole('navigation')).toHaveTextContent('None')
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled()
  })

  it('snaps a controlled page past the end back to the last page and says so', () => {
    const onPageChange = vi.fn()
    render(<Pagination page={5} pageSize={10} total={21} onPageChange={onPageChange} />)
    expect(onPageChange).toHaveBeenCalledWith(2)
    expect(screen.getByRole('navigation')).toHaveTextContent('21 of 21')
  })
})
