import { act, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ChatThread } from './ChatThread'

/** jsdom has no layout, so give the log element scroll geometry we control. */
function geometry(el: HTMLElement, { scrollHeight, clientHeight, scrollTop }: Record<string, number>) {
  const state = { scrollHeight, clientHeight, scrollTop }
  Object.defineProperty(el, 'scrollHeight', { get: () => state.scrollHeight, configurable: true })
  Object.defineProperty(el, 'clientHeight', { get: () => state.clientHeight, configurable: true })
  Object.defineProperty(el, 'scrollTop', {
    get: () => state.scrollTop,
    set: (v: number) => {
      state.scrollTop = v
    },
    configurable: true,
  })
  return state
}

describe('ChatThread', () => {
  it('is a log region with a name and shows its composer', () => {
    render(<ChatThread composer={<input aria-label="Message" />}>content</ChatThread>)
    expect(screen.getByRole('log', { name: 'Agent chat' })).toHaveTextContent('content')
    expect(screen.getByLabelText('Message')).toBeInTheDocument()
  })

  it('accepts another name', () => {
    render(<ChatThread label="Chat">x</ChatThread>)
    expect(screen.getByRole('log', { name: 'Chat' })).toBeInTheDocument()
  })

  it('scrolls to the newest content when already at the bottom', async () => {
    const { rerender } = render(<ChatThread>one</ChatThread>)
    const log = screen.getByRole('log')
    const state = geometry(log, { scrollHeight: 1000, clientHeight: 200, scrollTop: 800 })
    // the observer is created on mount; trigger it with new content
    state.scrollHeight = 1200
    await act(async () => {
      rerender(
        <ChatThread>
          one<p>two</p>
        </ChatThread>,
      )
    })
    await vi.waitFor(() => expect(state.scrollTop).toBe(1200))
    expect(screen.queryByRole('button', { name: 'Jump to latest' })).not.toBeInTheDocument()
  })

  it('shows Jump to latest only after scrolling up and new content arriving, and jumps', async () => {
    const { rerender } = render(<ChatThread>one</ChatThread>)
    const log = screen.getByRole('log')
    const state = geometry(log, { scrollHeight: 1000, clientHeight: 200, scrollTop: 800 })
    state.scrollTop = 100 // the reader scrolled up
    fireEvent.scroll(log)
    expect(screen.queryByRole('button', { name: 'Jump to latest' })).not.toBeInTheDocument()
    state.scrollHeight = 1300
    await act(async () => {
      rerender(
        <ChatThread>
          one<p>new</p>
        </ChatThread>,
      )
    })
    const jump = await screen.findByRole('button', { name: 'Jump to latest' })
    expect(state.scrollTop).toBe(100) // it did not yank the reader down
    await userEvent.click(jump)
    expect(state.scrollTop).toBe(1300)
    expect(screen.queryByRole('button', { name: 'Jump to latest' })).not.toBeInTheDocument()
  })

  it('hides Jump to latest when the reader scrolls back to the bottom', async () => {
    const { rerender } = render(<ChatThread>one</ChatThread>)
    const log = screen.getByRole('log')
    const state = geometry(log, { scrollHeight: 1000, clientHeight: 200, scrollTop: 100 })
    fireEvent.scroll(log)
    state.scrollHeight = 1300
    await act(async () => {
      rerender(
        <ChatThread>
          one<p>new</p>
        </ChatThread>,
      )
    })
    await screen.findByRole('button', { name: 'Jump to latest' })
    state.scrollTop = 1100
    fireEvent.scroll(log)
    expect(screen.queryByRole('button', { name: 'Jump to latest' })).not.toBeInTheDocument()
  })

  async function grow(
    rerender: (ui: React.ReactElement) => void,
    state: { scrollHeight: number },
    by = 100,
    followKey?: unknown,
  ) {
    state.scrollHeight += by
    await act(async () => {
      rerender(
        <ChatThread followKey={followKey}>
          one<p>{state.scrollHeight}</p>
        </ChatThread>,
      )
    })
  }

  it('stops following after even a small scroll up, while new text keeps coming', async () => {
    const { rerender } = render(<ChatThread>one</ChatThread>)
    const log = screen.getByRole('log')
    const state = geometry(log, { scrollHeight: 1000, clientHeight: 200, scrollTop: 800 })
    fireEvent.scroll(log)
    state.scrollTop = 780 // 20px up: still "near" the bottom, but the reader chose to move
    fireEvent.scroll(log)
    await grow(rerender, state)
    await screen.findByRole('button', { name: 'Jump to latest' })
    expect(state.scrollTop).toBe(780)
    await grow(rerender, state)
    expect(state.scrollTop).toBe(780)
  })

  it('stops following as soon as the wheel turns up, before the scroll lands', async () => {
    const { rerender } = render(<ChatThread>one</ChatThread>)
    const log = screen.getByRole('log')
    const state = geometry(log, { scrollHeight: 1000, clientHeight: 200, scrollTop: 800 })
    fireEvent.wheel(log, { deltaY: -40 })
    await grow(rerender, state)
    expect(state.scrollTop).toBe(800)
    await screen.findByRole('button', { name: 'Jump to latest' })
  })

  it('does not move the text under a finger, and follows again once it lifts at the bottom', async () => {
    const { rerender } = render(<ChatThread>one</ChatThread>)
    const log = screen.getByRole('log')
    const state = geometry(log, { scrollHeight: 1000, clientHeight: 200, scrollTop: 800 })
    fireEvent.touchStart(log)
    await grow(rerender, state)
    expect(state.scrollTop).toBe(800)
    state.scrollTop = 900 // dragged to the new end
    fireEvent.touchEnd(log)
    await grow(rerender, state)
    expect(state.scrollTop).toBe(1200)
  })

  it('follows again when a new question is sent, wherever the reader was', async () => {
    const { rerender } = render(<ChatThread followKey={1}>one</ChatThread>)
    const log = screen.getByRole('log')
    const state = geometry(log, { scrollHeight: 1000, clientHeight: 200, scrollTop: 800 })
    state.scrollTop = 100
    fireEvent.scroll(log)
    await grow(rerender, state, 100, 1)
    expect(state.scrollTop).toBe(100)
    await grow(rerender, state, 100, 2)
    expect(state.scrollTop).toBe(1200)
    expect(screen.queryByRole('button', { name: 'Jump to latest' })).not.toBeInTheDocument()
  })
})
