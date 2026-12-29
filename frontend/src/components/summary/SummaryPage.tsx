import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useIncident } from '@/hooks/useIncident'
import { useTextAutosave, type SaveState } from '@/hooks/useTextAutosave'
import { useTimeline } from '@/hooks/useTimeline'
import { formatMinutes } from '@/lib/timeSpent'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { RichTextEditor } from '@/components/common/RichTextEditor'
import { AI_DISABLED_HINT, useAiStatus } from '@/hooks/useAiConfig'
import { useUIStore } from '@/stores/uiStore'
import {
  DISPOSITION_COLORS, DISPOSITION_LABELS, INCIDENT_SOURCE_LABELS, SEVERITY_COLORS, SEVERITY_LABELS, SOURCE_NOT_RECORDED,
  STATUS_COLORS, STATUS_LABELS,
  type UpdateIncidentPayload,
} from '@/types/incident'
import { formatDateTime, formatRelative, getErrorMessage } from '@/lib/utils'
import apiClient from '@/lib/apiClient'
import { getSocket } from '@/lib/websocket'
import { FaRobot } from 'react-icons/fa6'

interface SummaryPageProps {
  incidentId: string
}

// ── Stat card ────────────────────────────────────────────────
// Chip colour classes (SEVERITY_COLORS / STATUS_COLORS) → theme colour tokens,
// so the cards match the severity/status chips used elsewhere.
const CHIP_COLOR_VARS: Record<string, string> = {
  'chip-crimson': 'var(--crimson)',
  'chip-red': 'var(--red)',
  'chip-yellow': 'var(--yellow)',
  'chip-blue': 'var(--blue)',
  'chip-green': 'var(--green)',
  'chip-purple': 'var(--purple)',
  'chip-muted': 'var(--text-muted)',
}

function StatCard({ title, value, color }: { title: string; value: string | number; color?: string }) {
  return (
    <div
      data-testid={`stat-${title.toLowerCase()}`}
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border)',
        borderTop: `2px solid ${color ?? 'var(--border)'}`,
        borderRadius: 'var(--radius-card)',
        padding: '12px 16px',
        minWidth: 0,
      }}
    >
      <h3
        style={{
          fontSize: 12,
          fontWeight: 500,
          color: 'var(--text-muted)',
          marginBottom: 4,
        }}
      >
        {title}
      </h3>
      <p
        style={{
          fontSize: 18,
          fontWeight: 500,
          color: color ?? 'var(--text-primary)',
          lineHeight: 1.3,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
        }}
        title={String(value)}
      >
        {value}
      </p>
    </div>
  )
}

const MONO_ROWS = new Set(['Reference', 'Created', 'Contained', 'Closed'])

// ── Save state indicator ──────────────────────────────────────

function SaveIndicator({ state }: { state: SaveState }) {
  if (state === 'idle') return null

  if (state === 'dirty' || state === 'saving') {
    const label = state === 'saving' ? 'Saving…' : 'Unsaved changes'
    return (
      <span style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 11, color: 'var(--yellow)' }}>
        <span
          style={{
            width: 6,
            height: 6,
            borderRadius: '50%',
            background: 'var(--yellow)',
            display: 'inline-block',
          }}
        />
        {label}
      </span>
    )
  }

  if (state === 'saved') {
    return (
      <span style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 11, color: 'var(--green)' }}>
        <span
          style={{
            width: 6,
            height: 6,
            borderRadius: '50%',
            background: 'var(--green)',
            display: 'inline-block',
          }}
        />
        Saved
      </span>
    )
  }

  if (state === 'error') {
    return (
      <span style={{ fontSize: 11, color: 'var(--red)' }}>
        Save failed - retrying
      </span>
    )
  }
  if (state === 'conflict') {
    return <span style={{ fontSize: 11, color: 'var(--red)' }}>Not saved</span>
  }
  return null
}

/** Plain text of saved HTML, to show the other version without rendering it */
function plainText(html: string): string {
  return new DOMParser().parseFromString(html, 'text/html').body.textContent?.trim() || '(empty)'
}

const noticeStyle: React.CSSProperties = {
  margin: '12px 16px 0',
  padding: '10px 12px',
  border: '1px solid var(--border)',
  borderLeft: '3px solid var(--yellow)',
  borderRadius: 8,
  background: 'var(--bg-elevated)',
  fontSize: 12,
  color: 'var(--text-secondary)',
  display: 'flex',
  flexDirection: 'column',
  gap: 8,
}

function OtherVersionText({ text }: { text: string }) {
  return (
    <details>
      <summary style={{ cursor: 'pointer' }}>Show their version</summary>
      <p style={{ marginTop: 6, whiteSpace: 'pre-wrap', color: 'var(--text-primary)', maxHeight: 160, overflowY: 'auto' }}>
        {plainText(text)}
      </p>
    </details>
  )
}

// ── Rich text section card ────────────────────────────────────
type RichTextFieldKey = keyof Pick<
  UpdateIncidentPayload,
  'executive_summary' | 'notes' | 'lessons_learned' | 'actions_todo'
>

interface RichTextSectionProps {
  title: React.ReactNode
  fieldKey: RichTextFieldKey
  content: string
  version: string
  incidentId: string
  placeholder?: string
  enableTaskList?: boolean
}

function RichTextSection({
  title,
  fieldKey,
  content,
  version,
  incidentId,
  placeholder,
  enableTaskList,
}: RichTextSectionProps) {
  const text = useTextAutosave({ incidentId, field: fieldKey, serverText: content, serverVersion: version })

  return (
    <div
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border)',
        borderRadius: 12,
        marginBottom: 16,
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '12px 16px',
          borderBottom: '1px solid var(--border)',
        }}
      >
        <h3 style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary)', display: 'flex', alignItems: 'center', gap: 6 }}>{title}</h3>
        <SaveIndicator state={text.state} />
      </div>
      {text.conflict && (
        <div role="alert" style={{ ...noticeStyle, borderLeftColor: 'var(--red)' }}>
          <span>
            Someone else saved this text after you opened it, so your changes were not saved. Choose which version to keep.
          </span>
          <OtherVersionText text={text.conflict.text} />
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="btn btn-accent btn-sm" onClick={text.keepMine}>Keep my text</button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={text.loadTheirs}>Load their version</button>
          </div>
        </div>
      )}
      {!text.conflict && text.remote && (
        <div role="status" style={noticeStyle}>
          <span>Someone else saved this text while you were editing. Your next save asks which version to keep.</span>
          <OtherVersionText text={text.remote.text} />
          <div>
            <button type="button" className="btn btn-ghost btn-sm" onClick={text.loadTheirs}>
              Load their version instead
            </button>
          </div>
        </div>
      )}
      <RichTextEditor
        content={text.initialText}
        syncContent={false}
        onEditor={text.onEditor}
        onChange={text.onChange}
        onBlur={text.flush}
        placeholder={placeholder}
        enableTaskList={enableTaskList}
      />
    </div>
  )
}

// ── AI Section ───────────────────────────────────────────────
interface AISectionProps {
  incidentId: string
  label: string
  content: string | null | undefined
  endpoint: string
  wsEvent: string
  disabled?: boolean
}

function AISection({ incidentId, label, content, endpoint, wsEvent, disabled = false }: AISectionProps) {
  const addToast = useUIStore((s) => s.addToast)
  const qc = useQueryClient()
  const [generating, setGenerating] = useState(false)

  useEffect(() => {
    const socket = getSocket()
    const failedEvent = wsEvent.replace('_ready', '_failed')
    const handler = () => qc.invalidateQueries({ queryKey: ['incident', incidentId] })
    const failed = (data: { message: string }) => addToast(`${label}: ${data.message}`, 'error')
    socket.on(wsEvent, handler)
    socket.on(failedEvent, failed)
    return () => {
      socket.off(wsEvent, handler)
      socket.off(failedEvent, failed)
    }
  }, [incidentId, qc, wsEvent, label, addToast])

  async function handleGenerate() {
    setGenerating(true)
    try {
      await apiClient.post(endpoint)
      addToast(`${label} generation started`, 'success')
    } catch (err) {
      addToast(getErrorMessage(err, `Failed to start ${label} generation`), 'error')
    } finally {
      setGenerating(false)
    }
  }

  return (
    <div
      data-testid={`ai-section-${label}`}
      aria-disabled={disabled}
      title={disabled ? AI_DISABLED_HINT : undefined}
      style={{
        background: 'var(--bg-surface)',
        border: '1px solid var(--border)',
        borderRadius: 12,
        marginBottom: 16,
        overflow: 'hidden',
        opacity: disabled ? 0.5 : 1,
        filter: disabled ? 'grayscale(1)' : undefined,
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '12px 16px',
          borderBottom: content ? '1px solid var(--border)' : undefined,
        }}
      >
        <h3 style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary)', display: 'flex', alignItems: 'center', gap: 6 }}>
          <FaRobot size={14} aria-hidden="true" style={{ color: 'var(--text-muted)' }} />
          {label}
        </h3>
        <button
          type="button"
          onClick={handleGenerate}
          disabled={generating || disabled}
          className="btn btn-ghost btn-sm"
          style={{ opacity: generating ? 0.6 : 1 }}
        >
          {generating ? 'Queued…' : content ? 'Regenerate' : 'Generate'}
        </button>
      </div>
      {content ? (
        <pre
          style={{
            padding: '12px 16px',
            fontSize: 13,
            color: 'var(--text-primary)',
            lineHeight: 1.6,
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
            fontFamily: 'inherit',
            margin: 0,
          }}
        >
          {content}
        </pre>
      ) : (
        <p style={{ padding: '12px 16px', fontSize: 13, color: 'var(--text-muted)' }}>
          {disabled
            ? AI_DISABLED_HINT
            : `No ${label.toLowerCase()} yet. Click Generate to create one using AI.`}
        </p>
      )}
    </div>
  )
}

// ── Page ──────────────────────────────────────────────────────
export function SummaryPage({ incidentId }: SummaryPageProps) {
  const { data: incident, isLoading } = useIncident(incidentId)
  const { disabled: aiDisabled } = useAiStatus()
  // Effort recorded on timeline entries (#165); untracked entries count for nothing
  const { data: entries = [] } = useTimeline(incidentId)
  const tracked = entries.filter((e) => e.time_spent_minutes != null)
  const effortMinutes = tracked.reduce((sum, e) => sum + (e.time_spent_minutes ?? 0), 0)

  if (isLoading) {
    return (
      <div className="flex justify-center py-16">
        <LoadingSpinner />
      </div>
    )
  }
  if (!incident) return null

  return (
    <div style={{ flex: 1, overflowY: 'auto', padding: 24 }}>
      <h2
        style={{
          fontSize: 18,
          fontWeight: 600,
          marginBottom: 16,
          color: 'var(--text-primary)',
        }}
      >
        Summary
      </h2>

      {/* Severity + Status */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fill, minmax(160px, 1fr))',
          gap: 16,
          marginBottom: 16,
        }}
      >
        <StatCard title="Severity" value={SEVERITY_LABELS[incident.severity]} color={CHIP_COLOR_VARS[SEVERITY_COLORS[incident.severity]]} />
        <StatCard title="Status" value={STATUS_LABELS[incident.status]} color={CHIP_COLOR_VARS[STATUS_COLORS[incident.status]]} />
        {/* Final disposition (#124) */}
        <StatCard
          title="Outcome"
          value={incident.disposition ? DISPOSITION_LABELS[incident.disposition] : 'Not set'}
          color={incident.disposition ? CHIP_COLOR_VARS[DISPOSITION_COLORS[incident.disposition]] : undefined}
        />
        {/* What triggered the investigation (#147) */}
        <StatCard
          title="Source"
          value={incident.source ? INCIDENT_SOURCE_LABELS[incident.source] : SOURCE_NOT_RECORDED}
        />
      </div>

      {/* Incident details */}
      <div
        style={{
          background: 'var(--bg-surface)',
          border: '1px solid var(--border)',
          borderRadius: 12,
          padding: 20,
          marginBottom: 16,
        }}
      >
        <h3
          style={{
            fontSize: 13,
            fontWeight: 600,
            marginBottom: 12,
            color: 'var(--text-primary)',
            display: 'flex',
            alignItems: 'center',
            gap: 8,
          }}
        >
          Incident details
        </h3>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
          <tbody>
            {[
              ['Reference', incident.incident_ref],
              ['Created', formatDateTime(incident.created_at)],
              ['Last updated', formatRelative(incident.updated_at)],
              ...(incident.contained_at ? [['Contained', formatDateTime(incident.contained_at)]] : []),
              ...(incident.closed_at ? [['Closed', formatDateTime(incident.closed_at)]] : []),
              ...(tracked.length > 0
                ? [['Time recorded', `${formatMinutes(effortMinutes)} on ${tracked.length} of ${entries.length} timeline entries`]]
                : []),
              ...(incident.attack_vector.length > 0
                ? [['Attack vector', incident.attack_vector.join(', ')]]
                : []),
            ].map(([label, value]) => (
              <tr key={label}>
                <td
                  style={{
                    padding: '8px 12px 8px 0',
                    color: 'var(--text-secondary)',
                    width: 160,
                    verticalAlign: 'top',
                  }}
                >
                  {label}
                </td>
                <td
                  style={{
                    padding: '8px 0',
                    color: 'var(--text-primary)',
                    // IDs and timestamps in mono; prose values in the interface font
                    fontFamily: MONO_ROWS.has(label) ? 'var(--font-mono)' : undefined,
                    fontVariantNumeric: 'tabular-nums',
                  }}
                >
                  {value}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Executive Summary */}
      <RichTextSection
        title="Executive summary"
        fieldKey="executive_summary"
        content={incident.executive_summary ?? ''}
        version={incident.text_versions['executive_summary']}
        incidentId={incidentId}
        placeholder="Write an executive summary of this incident…"
      />

      {/* Notes */}
      <RichTextSection
        title="Notes"
        fieldKey="notes"
        content={incident.notes ?? ''}
        version={incident.text_versions['notes']}
        incidentId={incidentId}
        placeholder="Investigation notes, observations, key findings…"
      />

      {/* Lessons Learned */}
      <RichTextSection
        title="Lessons learned"
        fieldKey="lessons_learned"
        content={incident.lessons_learned ?? ''}
        version={incident.text_versions['lessons_learned']}
        incidentId={incidentId}
        placeholder="What worked, what didn't, and what to improve for next time…"
      />

      {/* Actions To Do */}
      <RichTextSection
        title="Actions to do"
        fieldKey="actions_todo"
        content={incident.actions_todo ?? ''}
        version={incident.text_versions['actions_todo']}
        incidentId={incidentId}
        placeholder="Click ☑ Task to add a follow-up action item…"
        enableTaskList
      />

      {/* AI Summary */}
      <AISection
        incidentId={incidentId}
        label="AI Summary"
        content={incident.ai_summary}
        endpoint={`/incidents/${incidentId}/ai/summary`}
        disabled={aiDisabled}
        wsEvent="ai:summary_ready"
      />

      {/* AI Recommendations */}
      <AISection
        incidentId={incidentId}
        label="AI Recommendations"
        content={incident.ai_recommendations}
        endpoint={`/incidents/${incidentId}/ai/recommendations`}
        disabled={aiDisabled}
        wsEvent="ai:recommendations_ready"
      />
    </div>
  )
}
