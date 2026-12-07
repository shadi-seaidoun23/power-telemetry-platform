export interface Range {
  label: string;
  ms: number;
}

const MIN = 60_000;
const HOUR = 60 * MIN;

export const RANGES: Range[] = [
  { label: "15 min", ms: 15 * MIN },
  { label: "1 h", ms: HOUR },
  { label: "6 h", ms: 6 * HOUR },
  { label: "24 h", ms: 24 * HOUR },
  { label: "7 d", ms: 7 * 24 * HOUR },
];

interface Props {
  value: Range;
  onChange: (range: Range) => void;
}

export function RangePicker({ value, onChange }: Props) {
  return (
    <div className="range-picker" role="group" aria-label="Time range">
      {RANGES.map((range) => (
        <button
          key={range.label}
          type="button"
          aria-pressed={range.ms === value.ms}
          onClick={() => onChange(range)}
        >
          {range.label}
        </button>
      ))}
    </div>
  );
}
