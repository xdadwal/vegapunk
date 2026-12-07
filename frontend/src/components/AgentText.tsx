import type { ReactNode } from 'react'

/** Backticks around text make code; anything else, stray backticks included, is text. */
function code(text: string, keyPrefix: string): ReactNode[] {
  return text.split(/(`[^`\n]+`)/).map((part, i) =>
    part.length > 2 && part.startsWith('`') && part.endsWith('`') ? (
      <code key={`${keyPrefix}${i}`} className="vp-mono">
        {part.slice(1, -1)}
      </code>
    ) : (
      part
    ),
  )
}

/** Double asterisks around text make it bold (code may sit inside); a lone pair is text. */
function inline(text: string, keyPrefix: string): ReactNode[] {
  return text
    .split(/(\*\*[^*\n]+?\*\*)/)
    .map((part, i) =>
      part.length > 4 && part.startsWith('**') && part.endsWith('**') ? (
        <strong key={`${keyPrefix}b${i}`}>{code(part.slice(2, -2), `${keyPrefix}b${i}-`)}</strong>
      ) : (
        code(part, `${keyPrefix}${i}-`)
      ),
    )
}

/** One line of model text with `code` set in mono. React text, never HTML. */
export function AgentInline({ text }: { text: string }) {
  return <>{inline(text, 'i')}</>
}

type Block = { kind: 'p' | 'ul' | 'ol' | 'pre'; lines: string[] }

const BULLET = /^\s*[-*] /
const NUMBER = /^\s*\d+[.)] /
const FENCE = /^\s*```/

/** A paragraph's lines, split where they change between text, `- ` items and `1. ` items, so
 * a bold line with a list under it is a line and a list. */
function linesOf(lines: string[]): Block[] {
  const blocks: Block[] = []
  for (const line of lines) {
    const kind = BULLET.test(line) ? 'ul' : NUMBER.test(line) ? 'ol' : 'p'
    const text = kind === 'ul' ? line.replace(BULLET, '') : kind === 'ol' ? line.replace(NUMBER, '') : line
    const last = blocks[blocks.length - 1]
    if (last && last.kind === kind) last.lines.push(text)
    else blocks.push({ kind, lines: [text] })
  }
  return blocks
}

function blocksOf(text: string): Block[] {
  const blocks: Block[] = []
  let para: string[] = []
  let fence: string[] | null = null
  const endPara = () => {
    blocks.push(...linesOf(para))
    para = []
  }
  for (const line of text.replace(/\r\n/g, '\n').split('\n')) {
    if (fence) {
      // Inside ``` fences the lines are kept as they are, blank ones included.
      if (FENCE.test(line)) {
        if (fence.some((l) => l.trim() !== '')) blocks.push({ kind: 'pre', lines: fence })
        fence = null
      } else fence.push(line)
    } else if (FENCE.test(line)) {
      endPara()
      fence = []
    } else if (line.trim() === '') endPara()
    else para.push(line)
  }
  // An unclosed fence (an answer still streaming) shows what it has so far.
  if (fence && fence.some((l) => l.trim() !== '')) blocks.push({ kind: 'pre', lines: fence })
  endPara()
  return blocks
}

/**
 * The model's plain text as safe React elements: blank lines make paragraphs, `- ` lines a
 * list, `1. ` lines a numbered list (inside a paragraph too), ``` fences a block of code,
 * `backticks` mono and `**stars**` bold. It is never parsed as HTML, so a
 * log line cannot inject markup. With `caret`, a streaming caret sits at the end of the
 * last paragraph or list item, never on a line of its own.
 */
export function AgentText({ text, caret = false }: { text: string; caret?: boolean }) {
  const blocks = blocksOf(text)
  const tail = <span className="vp-caret" aria-hidden="true" />
  return (
    <>
      {blocks.map((block, b) => {
        const isLast = b === blocks.length - 1
        if (block.kind === 'pre')
          return (
            <pre key={b} className="vp-mono agent-pre">
              {block.lines.join('\n')}
              {caret && isLast && tail}
            </pre>
          )
        if (block.kind === 'p')
          return (
            <p key={b}>
              {block.lines.map((line, l) => (
                <span key={l}>
                  {l > 0 && <br />}
                  {inline(line, `${b}-${l}-`)}
                </span>
              ))}
              {caret && isLast && tail}
            </p>
          )
        const List = block.kind
        return (
          <List key={b}>
            {block.lines.map((line, l) => (
              <li key={l}>
                {inline(line, `${b}-${l}-`)}
                {caret && isLast && l === block.lines.length - 1 && tail}
              </li>
            ))}
          </List>
        )
      })}
    </>
  )
}
