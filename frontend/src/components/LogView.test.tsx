import { render, screen } from '@testing-library/react'

import { setTimeZone } from '../format'
import { LogView } from './LogView'

afterEach(() => setTimeZone('UTC'))

describe('LogView', () => {
  it('shows lines as plain text, never as markup', () => {
    const { container } = render(
      <LogView title="docker logs web" lines={['<b>bold</b> <img src=x onerror=alert(1)>']} />,
    )
    expect(screen.getByText('<b>bold</b> <img src=x onerror=alert(1)>')).toBeInTheDocument()
    expect(container.querySelector('b, img')).toBeNull()
  })

  it('names the source in the header and the log, with the toolbar beside it', () => {
    const { container } = render(
      <LogView title="docker logs web · times in UTC" toolbar={<button type="button">Pause</button>} lines={['a']} />,
    )
    const body = screen.getByRole('log', { name: 'docker logs web · times in UTC' })
    expect(body).toHaveClass('vp-log-body', 'vp-mono')
    expect(body).toHaveAttribute('aria-live', 'polite')
    expect(container.querySelector('.vp-log-head > span.vp-mono')).toHaveTextContent('docker logs web · times in UTC')
    expect(screen.getByRole('button', { name: 'Pause' })).toBeInTheDocument()
  })

  it('shows times 12-hour with seconds in the display zone, and levels as words for warn and error only', () => {
    setTimeZone('UTC')
    const { container } = render(
      <LogView
        lines={[
          { time: '2026-12-02T13:48:02Z', level: 'info', text: 'started' },
          { time: '2026-12-02T13:48:03Z', level: 'warn', text: 'slow' },
          { time: '14:02:11', level: 'error', text: 'failed' },
        ]}
      />,
    )
    expect(screen.getByText('1:48:02 PM')).toHaveClass('vp-log-time')
    expect(screen.getByText('14:02:11')).toHaveClass('vp-log-time')
    const lines = container.querySelectorAll('.vp-log-line')
    expect(lines[0].querySelector('.vp-log-level')).toBeNull()
    expect(lines[1]).toHaveClass('vp-log-warn')
    expect(lines[1].querySelector('.vp-log-level')).toHaveTextContent('WARN')
    expect(lines[2]).toHaveClass('vp-log-error')
    expect(lines[2].querySelector('.vp-log-level')).toHaveTextContent('ERROR')
  })

  it('says when there is nothing yet', () => {
    render(<LogView lines={[]} emptyText="No steps yet." />)
    expect(screen.getByText('No steps yet.')).toHaveClass('vp-log-empty')
  })

  it('keeps only the newest lines and says how many were dropped', () => {
    const lines = Array.from({ length: 1205 }, (_, i) => `line ${i}`)
    const { container } = render(<LogView lines={lines} />)
    expect(container.querySelectorAll('.vp-log-line')).toHaveLength(1000)
    expect(screen.queryByText('line 204')).toBeNull()
    expect(screen.getByText('line 205')).toBeInTheDocument()
    expect(screen.getByText('205 earlier lines dropped; showing the last 1,000.')).toBeInTheDocument()
  })

  it('follows the newest line, and stays put when follow is off', () => {
    const { rerender } = render(<LogView title="out" lines={['a']} />)
    const body = screen.getByRole('log', { name: 'out' })
    Object.defineProperty(body, 'scrollHeight', { configurable: true, value: 500 })
    rerender(<LogView title="out" lines={['a', 'b']} />)
    expect(body.scrollTop).toBe(500)
    body.scrollTop = 10
    rerender(<LogView title="out" lines={['a', 'b', 'c']} follow={false} />)
    expect(body.scrollTop).toBe(10)
    expect(body).toHaveAttribute('aria-live', 'off')
  })

  it('has no header without a title', () => {
    const { container } = render(<LogView lines={['a']} toolbar={<button type="button">Pause</button>} />)
    expect(container.querySelector('.vp-log-head')).toBeNull()
  })
})
