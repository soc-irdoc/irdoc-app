import { FaXmark } from 'react-icons/fa6'
import { ROLE_OPTIONS, type RoleMapping } from './roleMappings'

export function RoleOptions() {
  return <>{ROLE_OPTIONS.map((r) => <option key={r} value={r}>{r.replace('_', ' ')}</option>)}</>
}

interface Props {
  rows: RoleMapping[]
  onChange: (rows: RoleMapping[]) => void
  placeholder: string
}

/** Group → IRDoc role rows, for Entra ID and LDAP. */
export function RoleMappingsEditor({ rows, onChange, placeholder }: Props) {
  const update = (i: number, change: Partial<RoleMapping>) =>
    onChange(rows.map((row, idx) => (idx === i ? { ...row, ...change } : row)))

  return (
    <>
      {rows.map((mapping, i) => (
        <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <input
            type="text"
            className="form-input"
            style={{ flex: 1, minWidth: 0 }}
            placeholder={placeholder}
            aria-label={`Group ${i + 1}`}
            value={mapping.group}
            onChange={(e) => update(i, { group: e.target.value })}
          />
          <span style={{ fontSize: 12, color: 'var(--text-muted)', flexShrink: 0 }}>→</span>
          <div className="select-wrap" style={{ width: 150, flexShrink: 0 }}>
            <select
              className="form-input"
              aria-label={`Role for group ${i + 1}`}
              value={mapping.role}
              onChange={(e) => update(i, { role: e.target.value })}
            >
              <RoleOptions />
            </select>
          </div>
          <button
            type="button"
            className="icon-btn"
            style={{ color: 'var(--red)', flexShrink: 0 }}
            onClick={() => onChange(rows.filter((_, idx) => idx !== i))}
            aria-label="Remove mapping"
          ><FaXmark size={12} aria-hidden="true" /></button>
        </div>
      ))}
      <button
        type="button"
        className="btn btn-ghost btn-sm"
        style={{ alignSelf: 'flex-start' }}
        onClick={() => onChange([...rows, { group: '', role: 'analyst' }])}
      >
        Add mapping
      </button>
    </>
  )
}
