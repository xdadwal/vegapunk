import { act, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router'

import { LocationProbe } from './test-probe'
import { oneOf, pageOf, pageParam, sortOf, sortParams, useUrlState } from './useUrlState'

let set: (changes: Record<string, string>) => void = () => {}
let go: (to: string | number) => void = () => {}

function View() {
  const [view, setView] = useUrlState({ q: '', status: 'any', page: '' })
  set = setView
  go = useNavigate() as (to: string | number) => void
  return <output data-testid="view">{JSON.stringify(view)}</output>
}

function mount(path = '/list') {
  render(
    <MemoryRouter initialEntries={['/start', path]} initialIndex={1}>
      <Routes>
        <Route path="/list" element={<View />} />
        <Route path="*" element={<p>elsewhere</p>} />
      </Routes>
      <LocationProbe />
    </MemoryRouter>,
  )
}

const view = () => JSON.parse(screen.getByTestId('view').textContent ?? '{}')
const location = () => screen.getByTestId('location').textContent

describe('useUrlState', () => {
  it('reads values from the URL, and defaults for what is missing', () => {
    mount('/list?q=web&page=2')
    expect(view()).toEqual({ q: 'web', status: 'any', page: '2' })
  })

  it('writes several changes at once, and leaves defaults out of the URL', () => {
    mount('/list?q=web&page=2')
    act(() => set({ status: 'offline', page: '' }))
    expect(location()).toBe('/list?q=web&status=offline')
    act(() => set({ q: '' }))
    expect(location()).toBe('/list?status=offline')
  })

  it('keeps parameters it does not own', () => {
    mount('/list?other=1')
    act(() => set({ q: 'db' }))
    expect(location()).toBe('/list?other=1&q=db')
  })

  it('replaces the history entry, so Back leaves the page instead of undoing a filter', () => {
    mount()
    act(() => set({ q: 'a' }))
    act(() => set({ q: 'ab' }))
    act(() => go(-1))
    expect(location()).toBe('/start')
  })

  it('restores the view when the page is opened again from history', () => {
    mount()
    act(() => set({ status: 'offline' }))
    act(() => go('/containers/web'))
    act(() => go(-1))
    expect(view()).toEqual({ q: '', status: 'offline', page: '' })
  })
})

describe('URL value helpers', () => {
  it('oneOf keeps a known value and falls back for anything else', () => {
    expect(oneOf('offline', ['any', 'offline'] as const, 'any')).toBe('offline')
    expect(oneOf('nonsense', ['any', 'offline'] as const, 'any')).toBe('any')
  })

  it('pageOf reads a 1-based page number as a 0-based index', () => {
    expect(pageOf('3')).toBe(2)
    for (const bad of ['', '0', '-1', '1.5', 'x', '99999999999999999999']) expect(pageOf(bad)).toBe(0)
  })

  it('pageParam writes a 0-based index as a 1-based page, and the first page as nothing', () => {
    expect(pageParam(0)).toBe('')
    expect(pageParam(2)).toBe('3')
  })

  it('sortParams leaves the default sort out of the URL', () => {
    const fallback = { key: 'name', dir: 'asc' } as const
    expect(sortParams(fallback, fallback)).toEqual({ sort: '', dir: '' })
    expect(sortParams({ key: 'cpu_pct', dir: 'desc' }, fallback)).toEqual({ sort: 'cpu_pct', dir: 'desc' })
    expect(sortParams({ key: 'name', dir: 'desc' }, fallback)).toEqual({ sort: 'name', dir: 'desc' })
    expect(sortParams(null, null)).toEqual({ sort: '', dir: '' })
  })

  it('sortOf keeps a sortable column and a direction, else the fallback', () => {
    const keys = ['name', 'cpu_pct']
    const fallback = { key: 'name', dir: 'asc' } as const
    expect(sortOf('cpu_pct', 'desc', keys, fallback)).toEqual({ key: 'cpu_pct', dir: 'desc' })
    expect(sortOf('cpu_pct', '', keys, fallback)).toEqual({ key: 'cpu_pct', dir: 'asc' })
    expect(sortOf('image', 'desc', keys, fallback)).toEqual(fallback)
    expect(sortOf('', '', keys, null)).toBeNull()
  })
})
