import { compactTokens, chatSections, thinkingText } from './chatDetails'
import type { ChatDetails } from '../types'

const DETAILS: ChatDetails = {
  answers: 3,
  failed: 1,
  model: 'glm-5.3-flash',
  thinking: 'on',
  effort: 'high',
  tokens: { input: 40000, cached: 12000, output: 2100, reasoning: 0 },
  cost: 0.0213,
  priced: true,
  currency: 'INR',
  since: null,
  context: { used: 18200, budget: 64000, compact_at: 0.85 },
  average_seconds: 74,
  tokens_per_second: 28.4,
  title: 'Why?',
  first_at: '2026-12-05T13:44:00Z',
  last_at: '2026-12-05T14:09:00Z',
  keep_days: 7,
}

const rows = (sections: ReturnType<typeof chatSections>, title: string) =>
  Object.fromEntries((sections.find((s) => s.title === title)?.items ?? []).map((i) => [i.label, i.value]))

describe('chat details', () => {
  it('shortens token counts', () => {
    expect([950, 1000, 1234, 18_200, 64_000, 1_400_000, 2_000_000].map(compactTokens)).toEqual([
      '950',
      '1k',
      '1.2k',
      '18k',
      '64k',
      '1.4M',
      '2M',
    ])
  })

  it('says how the model thinks', () => {
    expect(thinkingText('on', 'high')).toBe('On, high effort')
    expect(thinkingText('off', 'low')).toBe('Off')
    expect(thinkingText(null, null)).toBe('Model default')
  })

  it('shows what was recorded', () => {
    const s = chatSections(DETAILS, { model: 'configured' })
    expect(rows(s, 'Model')).toEqual({ Model: 'glm-5.3-flash', Thinking: 'On, high effort' })
    const meter = s.find((x) => x.title === 'Context')?.meter
    expect(meter).toMatchObject({ value: 18200, max: 64000, mark: 54400, display: '18k of 64k tokens' })
    expect(meter?.hint).toBe('Older messages are summarised at the line (85%).')
    expect(rows(s, 'Usage')).toEqual({
      'Tokens in': '52,000',
      'From cache': '12,000',
      'Tokens out': '2,100',
      Cost: '₹0.0213',
    })
    expect(rows(s, 'Answers')).toMatchObject({
      Answers: '3 (1 failed)',
      'Average time': '1 min 14 s',
      Speed: '28.4 tokens/s',
    })
  })

  it('names the configured model before the first answer, and says what is not known yet', () => {
    const s = chatSections(null, { model: 'configured', thinking: 'off' })
    expect(rows(s, 'Model')).toEqual({ Model: 'configured', Thinking: 'Off' })
    expect(s.find((x) => x.title === 'Context')?.note).toBe('Shown after the next answer.')
    expect(rows(s, 'Usage')['Tokens in']).toBeNull()
    expect(rows(s, 'Answers')).toMatchObject({ Answers: '0', Started: null })
  })

  it('says since when the totals count after a reset', () => {
    const s = chatSections({ ...DETAILS, since: '2026-12-05T13:50:00Z' }, {})
    expect(s.find((x) => x.title === 'Usage')?.note).toMatch(/^Since .*1:50 PM UTC$/)
    expect(chatSections(DETAILS, {}).find((x) => x.title === 'Usage')?.note).toBeUndefined()
  })

  it('links to the prices when none are set', () => {
    const s = chatSections({ ...DETAILS, cost: null, priced: false }, {})
    const cost = rows(s, 'Usage').Cost as { props: { to: string } }
    expect(cost.props.to).toBe('/settings')
  })
})
