type Props = { values: (number | null)[]; label: string; width?: number; height?: number }

const PAD = 6
// Room kept at the end of an empty line for its "No data".
const EMPTY_TEXT_WIDTH = 44

export function Sparkline({ values, label, width = 96, height = 32 }: Props) {
  const numbers = values.filter((v): v is number => v !== null)
  // Fewer than two values: keep the size, as the design system does, with a dashed line and
  // "No data" at its end, so the card beside it doesn't shift.
  if (numbers.length < 2) {
    const middle = Math.round(height / 2) + 0.5
    return (
      <svg
        className="vp-spark vp-spark-empty"
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${label}: No data`}
        focusable="false"
      >
        <line
          x1={PAD}
          x2={Math.max(PAD, width - PAD - EMPTY_TEXT_WIDTH)}
          y1={middle}
          y2={middle}
          className="vp-spark-empty-line"
        />
        <text x={width - PAD} y={middle} className="vp-spark-empty-text" textAnchor="end" dominantBaseline="middle">
          No data
        </text>
      </svg>
    )
  }

  const min = Math.min(...numbers)
  const span = Math.max(...numbers) - min || 1
  const x = (i: number) => PAD + (i * (width - 2 * PAD)) / (values.length - 1)
  const y = (v: number) => PAD + (height - 2 * PAD) * (1 - (v - min) / span)

  let path = ''
  let drawing = false
  values.forEach((v, i) => {
    if (v === null) {
      drawing = false
      return
    }
    const at = `${x(i).toFixed(1)} ${y(v).toFixed(1)}`
    path += drawing ? `L${at}` : `M${at}L${at}`
    drawing = true
  })

  let last = values.length - 1
  while (values[last] === null) last -= 1

  return (
    <svg
      className="vp-spark"
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={label}
      focusable="false"
    >
      <path
        d={path}
        fill="none"
        className="vp-spark-line"
        strokeWidth={2}
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      <circle
        cx={x(last)}
        cy={y(values[last] as number)}
        r={4}
        className="vp-spark-dot"
        style={{ fill: 'var(--chart-1)' }}
      />
    </svg>
  )
}
