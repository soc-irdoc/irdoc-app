import { useRef, useState } from 'react'
import { Modal } from '@/components/common/Modal'
import { getErrorMessage } from '@/lib/utils'
import { DEFAULT_FILENAME_PATTERN, PLACEHOLDERS, patternProblem, previewFilename } from '@/lib/reportFilename'

interface Props {
  initial: string
  templateName: string
  readOnly: boolean
  onSave: (pattern: string) => Promise<unknown>
  onClose: () => void
}

export function FilenamePatternModal({ initial, templateName, readOnly, onSave, onClose }: Props) {
  const [pattern, setPattern] = useState(initial)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const problem = pattern.trim() ? patternProblem(pattern.trim()) : null

  const insert = (key: string) => {
    const input = inputRef.current
    const start = input?.selectionStart ?? pattern.length
    const end = input?.selectionEnd ?? pattern.length
    const next = `${pattern.slice(0, start)}{${key}}${pattern.slice(end)}`
    setPattern(next)
    requestAnimationFrame(() => {
      input?.focus()
      const caret = start + key.length + 2
      input?.setSelectionRange(caret, caret)
    })
  }

  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      await onSave(pattern.trim())
      onClose()
    } catch (err) {
      setError(getErrorMessage(err, 'Could not save the file name'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal title="File name of downloaded reports" onClose={onClose} size="md">
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, fontSize: 13 }}>
        <p style={{ margin: 0, color: 'var(--text-secondary)' }}>
          {readOnly
            ? 'Built-in templates use the default name. Duplicate the template to choose your own.'
            : 'Leave empty for the default name. Characters that Windows and SharePoint don\'t allow are replaced by "-".'}
        </p>

        <div>
          <label htmlFor="filename-pattern" className="form-label">Pattern</label>
          <input
            id="filename-pattern"
            ref={inputRef}
            className="form-input"
            value={readOnly ? DEFAULT_FILENAME_PATTERN : pattern}
            placeholder={DEFAULT_FILENAME_PATTERN}
            onChange={(e) => setPattern(e.target.value)}
            disabled={readOnly}
            maxLength={200}
            aria-invalid={!!problem}
            aria-describedby="filename-preview"
            style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }}
          />
          {problem && <div role="alert" style={{ color: 'var(--red)', fontSize: 12, marginTop: 6 }}>{problem}</div>}
        </div>

        <div id="filename-preview" style={{ color: 'var(--text-secondary)' }}>
          Example: <span style={{ fontFamily: 'var(--font-mono)', fontSize: 12, color: 'var(--text-primary)' }}>
            {previewFilename(readOnly ? '' : pattern, templateName)}
          </span>
        </div>

        {!readOnly && (
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
            <caption style={{ textAlign: 'left', color: 'var(--text-muted)', paddingBottom: 6 }}>
              Placeholders (click to insert)
            </caption>
            <tbody>
              {PLACEHOLDERS.map((p) => (
                <tr key={p.key} style={{ borderTop: '1px solid var(--border)' }}>
                  <td style={{ padding: '4px 8px 4px 0', whiteSpace: 'nowrap' }}>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }}
                      onClick={() => insert(p.key)}
                    >
                      {`{${p.key}}`}
                    </button>
                  </td>
                  <td style={{ padding: '4px 0', color: 'var(--text-secondary)' }}>{p.label}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 12 }}>{error}</div>}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>
            {readOnly ? 'Close' : 'Cancel'}
          </button>
          {!readOnly && (
            <button type="button" className="btn btn-accent btn-sm" onClick={save} disabled={saving || !!problem}>
              {saving ? 'Saving…' : 'Save'}
            </button>
          )}
        </div>
      </div>
    </Modal>
  )
}
