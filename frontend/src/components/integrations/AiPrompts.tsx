import { useEffect, useState } from 'react'
import { FaChevronDown, FaChevronUp } from 'react-icons/fa6'
import { useAiPrompts, useResetAiPrompt, useSaveAiPrompt } from '@/hooks/useAiConfig'
import type { AiPrompt, AiPromptFormat, AiPromptKey } from '@/hooks/useAiConfig'
import { getErrorMessage } from '@/lib/utils'
import { useUIStore } from '@/stores/uiStore'
import { hintStyle } from './settingsCardStyles'

const PROMPTS: Record<AiPromptKey, { label: string; usedFor: string }> = {
  management: { label: 'Management', usedFor: 'Management and custom reports, and the AI Summary' },
  analyst: { label: 'Analyst', usedFor: 'Technical reports' },
  legal: { label: 'Legal', usedFor: 'Legal and compliance reports' },
  recommendations: { label: 'Recommendations', usedFor: 'AI Recommendations' },
}

/** The parser's message, or null when the text is fine. The server checks again. */
function jsonProblem(text: string): string | null {
  try {
    const parsed: unknown = JSON.parse(text)
    return typeof parsed === 'object' && parsed !== null && Object.keys(parsed).length > 0
      ? null
      : 'The JSON must be an object { } or a list [ ] with at least one entry.'
  } catch (err) {
    return `Not valid JSON: ${err instanceof Error ? err.message : 'check the syntax'}`
  }
}

function PromptEditor({ prompt, rules, maxLength }: { prompt: AiPrompt; rules: string[]; maxLength: number }) {
  const addToast = useUIStore((s) => s.addToast)
  const save = useSaveAiPrompt()
  const reset = useResetAiPrompt()
  const [open, setOpen] = useState(false)
  const [format, setFormat] = useState<AiPromptFormat>(prompt.format)
  const [text, setText] = useState(prompt.text)

  // After a save or reset. Saving one prompt leaves unsaved edits of the others alone.
  useEffect(() => {
    setFormat(prompt.format)
    setText(prompt.text)
  }, [prompt.format, prompt.text])

  const { label, usedFor } = PROMPTS[prompt.key]
  const id = `prompt-${prompt.key}`
  const changed = text.trim() !== prompt.text || format !== prompt.format
  const problem = !text.trim()
    ? 'Enter the instructions, or reset them to the default.'
    : text.trim().length > maxLength
    ? `At most ${maxLength} characters (now ${text.trim().length}).`
    : format === 'json' && changed
    ? jsonProblem(text)
    : null

  async function handleSave() {
    try {
      await save.mutateAsync({ key: prompt.key, format, text })
      addToast(`${label} prompt saved`, 'success')
    } catch (err) {
      addToast(getErrorMessage(err, 'Failed to save the prompt'), 'error')
    }
  }

  async function handleReset() {
    if (!prompt.customized) {
      setFormat('text')
      setText(prompt.default)
      return
    }
    try {
      await reset.mutateAsync(prompt.key)
      addToast(`${label} prompt reset to the default`, 'success')
    } catch (err) {
      addToast(getErrorMessage(err, 'Failed to reset the prompt'), 'error')
    }
  }

  return (
    <div style={{ borderTop: '1px solid var(--border)' }}>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((v) => !v)}
        style={{ width: '100%', display: 'flex', alignItems: 'center', gap: 10, padding: '12px 20px', background: 'none', border: 'none', cursor: 'pointer', textAlign: 'left' }}
      >
        <span style={{ flex: 1, minWidth: 0 }}>
          <span style={{ display: 'block', fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }}>{label}</span>
          <span style={{ display: 'block', fontSize: 12, color: 'var(--text-muted)' }}>{usedFor}</span>
        </span>
        {prompt.customized && <span className="chip chip-blue">Customized</span>}
        {open ? <FaChevronUp size={10} aria-hidden="true" /> : <FaChevronDown size={10} aria-hidden="true" />}
      </button>

      {open && (
        <div id={id} style={{ padding: '0 20px 16px', display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div role="radiogroup" aria-label={`Format of the ${label} prompt`} style={{ display: 'flex', gap: 16, fontSize: 12, color: 'var(--text-secondary)' }}>
            {(['text', 'json'] as const).map((f) => (
              <label key={f} style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input type="radio" name={`${id}-format`} checked={format === f} onChange={() => setFormat(f)} />
                {f === 'text' ? 'Text' : 'JSON'}
              </label>
            ))}
          </div>
          <textarea
            className="form-input"
            aria-label={`${label} instructions`}
            aria-invalid={!!problem}
            rows={10}
            value={text}
            onChange={(e) => setText(e.target.value)}
            spellCheck={format === 'text'}
            style={{ resize: 'vertical', fontSize: 13, lineHeight: 1.5, fontFamily: format === 'json' ? 'var(--font-mono)' : 'var(--font-sans)' }}
          />
          {problem && <p role="alert" style={{ fontSize: 12, color: 'var(--red)' }}>{problem}</p>}
          {format === 'json' && (
            <p style={{ ...hintStyle, marginTop: 0 }}>
              The AI gets the JSON exactly as you write it. It still answers in normal text.
            </p>
          )}
          <div style={{ ...hintStyle, marginTop: 0 }}>
            Always added by IRDoc:
            <ul style={{ margin: '4px 0 0', paddingLeft: 18, listStyle: 'disc' }}>
              {rules.map((rule) => <li key={rule}>{rule}</li>)}
            </ul>
          </div>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={handleReset}
              disabled={reset.isPending || (!prompt.customized && !changed)}
            >
              Reset to default
            </button>
            <button
              type="button"
              className="btn btn-accent btn-sm"
              onClick={handleSave}
              disabled={save.isPending || !changed || !!problem}
            >
              {save.isPending ? 'Saving…' : 'Save prompt'}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

/** The instructions the AI gets, replaceable per org (#212). */
export function AiPrompts() {
  const { data, isError } = useAiPrompts()

  return (
    <div style={{ background: 'var(--bg-surface)', border: '1px solid var(--border)', borderRadius: 12, overflow: 'hidden', marginTop: 16 }}>
      <div style={{ padding: '16px 20px' }}>
        <p style={{ fontSize: 14, fontWeight: 600, color: 'var(--text-primary)' }}>Prompts</p>
        <p style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
          Replace the built-in instructions with your own, for every provider. After a change, existing AI reports are
          rewritten from scratch the next time they are generated.
        </p>
      </div>
      {isError && <p role="alert" style={{ padding: '0 20px 16px', fontSize: 12, color: 'var(--red)' }}>The prompts could not be loaded.</p>}
      {data?.prompts.map((prompt) => (
        <PromptEditor key={prompt.key} prompt={prompt} rules={data.rules} maxLength={data.max_length} />
      ))}
    </div>
  )
}
