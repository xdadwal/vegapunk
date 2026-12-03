import { containerLabel } from './containerStatus'

describe('containerLabel', () => {
  it.each([
    ['running', null, 'Running'],
    ['running', 'healthy', 'Running'],
    ['running', 'unhealthy', 'Unhealthy'],
    ['restarting', null, 'Restarting'],
    ['paused', null, 'Paused'],
    ['exited', null, 'Exited'],
    ['dead', null, 'Dead'],
    ['', null, 'No status'],
  ])('%s (%s) reads %s', (state, health, word) => {
    expect(containerLabel({ state, health })).toBe(word)
  })
})
