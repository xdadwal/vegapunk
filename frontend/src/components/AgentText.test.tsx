import { render, screen } from '@testing-library/react'

import { AgentText } from './AgentText'

describe('AgentText', () => {
  it('makes paragraphs', () => {
    const { container } = render(<AgentText text={'First paragraph.\n\nSecond paragraph.'} />)
    expect(container.querySelectorAll('p')).toHaveLength(2)
  })

  it('keeps single line breaks inside a paragraph', () => {
    const { container } = render(<AgentText text={'line one\nline two'} />)
    expect(container.querySelectorAll('p')).toHaveLength(1)
    expect(container.querySelectorAll('br')).toHaveLength(1)
  })

  it('makes bullet lists and numbered lists', () => {
    const { container } = render(<AgentText text={'- one\n- two\n\n1. first\n2) second'} />)
    expect(container.querySelectorAll('ul > li')).toHaveLength(2)
    expect(container.querySelectorAll('ol > li')).toHaveLength(2)
    expect(screen.getByText('second')).toBeVisible()
  })

  it('sets double-starred text in bold, with code inside it, and leaves a lone pair as text', () => {
    const { container } = render(<AgentText text="**Host `nas-01`** is fine, 2 ** 3 is not bold." />)
    const bold = container.querySelector('strong') as HTMLElement
    expect(bold).toHaveTextContent('Host nas-01')
    expect(screen.getByText('nas-01').tagName).toBe('CODE')
    expect(container.querySelectorAll('strong')).toHaveLength(1)
    expect(container).toHaveTextContent('2 ** 3 is not bold.')
  })

  it('makes a list of the item lines under a line of text in the same paragraph', () => {
    const { container } = render(<AgentText text={'**Host**\n- CPU fine\n- disk fine\nAll good.'} />)
    expect(container.querySelectorAll('ul > li')).toHaveLength(2)
    expect(container.querySelectorAll('p')).toHaveLength(2)
    expect(container.firstElementChild?.tagName).toBe('P')
  })

  it('keeps a fenced block as written, in mono, and drops an empty one', () => {
    const { container } = render(<AgentText text={'Before.\n\n```json\n{\n\n  "a": 1\n}\n```\n\n```\n```\nAfter.'} />)
    const pre = container.querySelectorAll('pre')
    expect(pre).toHaveLength(1)
    expect(pre[0].textContent).toBe('{\n\n  "a": 1\n}')
    expect(container).not.toHaveTextContent('```')
    expect(screen.getByText('After.')).toBeVisible()
  })

  it('sets backticked text in mono', () => {
    render(<AgentText text="Run `docker ps` on `nas-01`." />)
    expect(screen.getByText('docker ps')).toHaveClass('vp-mono')
    expect(screen.getByText('docker ps').tagName).toBe('CODE')
    expect(screen.getByText('nas-01').tagName).toBe('CODE')
  })

  it('never renders markup', () => {
    const attack = '<img src=x onerror=alert(1)> and <script>alert(2)</script> <b>bold</b>'
    const { container } = render(<AgentText text={attack} />)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
    expect(container.textContent).toBe(attack)
  })

  it('never renders markup inside code, lists or steps either', () => {
    const { container } = render(<AgentText text={'- <img src=x onerror=1>\n- `<script>x</script>`'} />)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('code')?.textContent).toBe('<script>x</script>')
  })

  it('keeps a stray or unbalanced backtick as plain text', () => {
    for (const text of ['one ` two', 'a `c d', 'a `` b', 'trailing `']) {
      const { container, unmount } = render(<AgentText text={text} />)
      expect(container.querySelector('code'), text).toBeNull()
      expect(container.textContent).toBe(text)
      unmount()
    }
  })

  it('handles empty and whitespace-only text', () => {
    expect(render(<AgentText text="" />).container).toBeEmptyDOMElement()
    expect(render(<AgentText text={'  \n\n  '} />).container).toBeEmptyDOMElement()
  })

  it('handles Windows line endings', () => {
    const { container } = render(<AgentText text={'a\r\n\r\nb'} />)
    expect(container.querySelectorAll('p')).toHaveLength(2)
  })

  it('handles a very long unbroken line', () => {
    const { container } = render(<AgentText text={'x'.repeat(50_000)} />)
    expect(container.textContent).toHaveLength(50_000)
  })
})

describe('plainAgentText', () => {
  it('takes out inline code and bold markers, keeping stray ones', async () => {
    const { plainAgentText } = await import('./agentPlain')
    expect(plainAgentText('`jobs` keeps **restarting** at `/etc/jobs/config.yaml`')).toBe(
      'jobs keeps restarting at /etc/jobs/config.yaml',
    )
    expect(plainAgentText('a lone ` and ** stay')).toBe('a lone ` and ** stay')
    expect(plainAgentText('plain')).toBe('plain')
  })
})
