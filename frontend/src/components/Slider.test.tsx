import { fireEvent, render, screen } from '@testing-library/react'

import { Slider } from './Slider'

describe('Slider', () => {
  it('is a labelled range that shows its value with the unit, the min and max, and the hint', () => {
    render(
      <Slider
        label="High memory"
        value={80}
        min={50}
        max={99}
        unit="%"
        hint="Above this a container is looked into."
        onChange={() => {}}
      />,
    )
    const range = screen.getByRole('slider', { name: 'High memory' })
    expect(range).toHaveValue('80')
    expect(range).toHaveAttribute('aria-valuetext', '80%')
    expect(range).toHaveAccessibleDescription('Above this a container is looked into.')
    expect(screen.getByText('80%')).toHaveClass('vp-slider-value')
    expect(screen.getByText('50%')).toBeInTheDocument()
    expect(screen.getByText('99%')).toBeInTheDocument()
  })

  it('reports a number when controlled and keeps the value it is given', () => {
    const onChange = vi.fn()
    render(<Slider label="Restarts" value={3} max={10} onChange={onChange} />)
    fireEvent.change(screen.getByRole('slider'), { target: { value: '6' } })
    expect(onChange).toHaveBeenCalledWith(6)
    expect(screen.getByRole('slider')).toHaveValue('3')
  })

  it('manages its own value from defaultValue', () => {
    render(<Slider label="Retention" defaultValue={20} unit=" GB" />)
    fireEvent.change(screen.getByRole('slider'), { target: { value: '40' } })
    expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '40 GB')
    expect(screen.getByText('40 GB')).toBeInTheDocument()
  })

  it('formats numbers with separators', () => {
    render(<Slider label="Log size" value={1500} max={10000} unit=" MB" onChange={() => {}} />)
    expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', '1,500 MB')
    expect(screen.getByText('10,000 MB')).toBeInTheDocument()
  })

  it('can be disabled, greyed as a whole', () => {
    const { container } = render(<Slider label="Fixed" value={5} disabled hint="Set in the settings file." />)
    expect(screen.getByRole('slider')).toBeDisabled()
    expect(container.firstChild).toHaveClass('vp-field', 'vp-slider-field', 'vp-slider-disabled')
  })
})
