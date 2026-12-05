import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'

import { Select } from './Select'

const OPTIONS = [
  { value: '', label: 'Choose a host…' },
  { value: 'nas', label: 'nas-01' },
  { value: 'pi', label: 'pi-garage', disabled: true },
  { value: 'media', label: 'media-box' },
]

function Picker({ onPick = () => {}, ...rest }: { onPick?: (v: string) => void; error?: string; name?: string }) {
  const [value, setValue] = useState('')
  return (
    <>
      <Select
        label="Host"
        hint="Where it runs."
        options={OPTIONS}
        value={value}
        onChange={(e) => {
          setValue(e.target.value)
          onPick(e.target.value)
        }}
        {...rest}
      />
      <button type="button">Elsewhere</button>
    </>
  )
}

describe('Select', () => {
  it('is a labelled combobox showing a muted placeholder, with its hint as description', () => {
    render(<Picker />)
    const box = screen.getByRole('combobox', { name: 'Host' })
    expect(box).toHaveAttribute('aria-haspopup', 'listbox')
    expect(box).toHaveAttribute('aria-expanded', 'false')
    expect(box).toHaveTextContent('Choose a host…')
    expect(box).toHaveClass('vp-input', 'vp-select', 'vp-select-placeholder')
    expect(box).toHaveAccessibleDescription('Where it runs.')
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
  })

  it('opens on click, marks the chosen option, and picks with a click', async () => {
    const onPick = vi.fn()
    render(<Picker onPick={onPick} />)
    const box = screen.getByRole('combobox', { name: 'Host' })
    await userEvent.click(box)
    expect(box).toHaveAttribute('aria-expanded', 'true')
    const list = screen.getByRole('listbox', { name: 'Host' })
    expect(box).toHaveAttribute('aria-controls', list.id)
    expect(screen.getByRole('option', { name: 'Choose a host…' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('option', { name: 'pi-garage' })).toHaveAttribute('aria-disabled', 'true')
    await userEvent.click(screen.getByRole('option', { name: 'media-box' }))
    expect(onPick).toHaveBeenCalledWith('media')
    expect(box).toHaveTextContent('media-box')
    expect(box).not.toHaveClass('vp-select-placeholder')
    expect(box).toHaveFocus()
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
  })

  it('moves with the arrows past disabled options, and Enter picks', async () => {
    const onPick = vi.fn()
    render(<Picker onPick={onPick} />)
    const box = screen.getByRole('combobox', { name: 'Host' })
    box.focus()
    await userEvent.keyboard('{ArrowDown}')
    expect(box).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { name: 'Choose a host…' }).id)
    await userEvent.keyboard('{ArrowDown}{ArrowDown}')
    expect(box).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { name: 'media-box' }).id)
    await userEvent.keyboard('{Enter}')
    expect(onPick).toHaveBeenCalledWith('media')
  })

  it('jumps with Home, End and typed letters', async () => {
    render(<Picker />)
    const box = screen.getByRole('combobox', { name: 'Host' })
    box.focus()
    await userEvent.keyboard('{End}')
    expect(box).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { name: 'media-box' }).id)
    await userEvent.keyboard('{Home}')
    expect(box).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { name: 'Choose a host…' }).id)
    await userEvent.keyboard('n')
    expect(box).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { name: 'nas-01' }).id)
  })

  it('closes on Escape or a click outside without changing the value', async () => {
    const onPick = vi.fn()
    render(<Picker onPick={onPick} />)
    const box = screen.getByRole('combobox', { name: 'Host' })
    await userEvent.click(box)
    await userEvent.keyboard('{ArrowDown}{Escape}')
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
    expect(box).toHaveFocus()
    await userEvent.click(box)
    await userEvent.click(screen.getByRole('button', { name: 'Elsewhere' }))
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
    expect(onPick).not.toHaveBeenCalled()
    expect(box).toHaveTextContent('Choose a host…')
  })

  it('ignores a click on a disabled option', async () => {
    const onPick = vi.fn()
    render(<Picker onPick={onPick} />)
    await userEvent.click(screen.getByRole('combobox', { name: 'Host' }))
    await userEvent.click(screen.getByRole('option', { name: 'pi-garage' }))
    expect(onPick).not.toHaveBeenCalled()
    expect(screen.getByRole('listbox')).toBeInTheDocument()
  })

  it('marks an error and submits the value under its name', async () => {
    const { container } = render(<Picker error="Choose one." name="host" />)
    const box = screen.getByRole('combobox', { name: 'Host' })
    expect(box).toHaveAttribute('aria-invalid', 'true')
    expect(box).toHaveAccessibleDescription('Choose one.')
    await userEvent.click(box)
    await userEvent.click(screen.getByRole('option', { name: 'nas-01' }))
    expect(container.querySelector('input[type="hidden"][name="host"]')).toHaveValue('nas')
  })

  it('does not open while disabled', async () => {
    render(<Select label="Host" options={OPTIONS} disabled />)
    const box = screen.getByRole('combobox', { name: 'Host' })
    expect(box).toBeDisabled()
    await userEvent.click(box)
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
  })
})
