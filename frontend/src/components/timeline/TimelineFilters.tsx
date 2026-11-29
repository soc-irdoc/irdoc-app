import type { EntryType } from '@/types/timeline'
import { FaDownload } from 'react-icons/fa6'

const FILTER_OPTIONS: Array<{ value: EntryType | 'all'; label: string }> = [
  { value: 'all',         label: 'All' },
  { value: 'detection',   label: 'Detection' },
  { value: 'analysis',    label: 'Analysis' },
  { value: 'containment', label: 'Containment' },
  { value: 'evidence',    label: 'Evidence' },
  { value: 'comms',       label: 'Comms' },
  { value: 'note',        label: 'Note' },
]

interface TimelineFiltersProps {
  active: EntryType | 'all'
  onChange: (filter: EntryType | 'all') => void
  onExportCSV: () => void
}

export function TimelineFilters({ active, onChange, onExportCSV }: TimelineFiltersProps) {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 8,
        marginBottom: 16,
        flexWrap: 'wrap',
      }}
    >
      <div style={{ flex: 1 }}>
        <div className="segmented" role="group" aria-label="Filter by entry type">
          {FILTER_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              onClick={() => onChange(opt.value)}
              aria-pressed={active === opt.value}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>
      <button
        className="btn btn-ghost btn-sm"
        onClick={onExportCSV}
        title="Export timeline as CSV"
      >
        <FaDownload size={12} aria-hidden="true" /> Export CSV
      </button>
    </div>
  )
}
