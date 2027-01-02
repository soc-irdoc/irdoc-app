import { useCallback, useState } from 'react'
// Card hover, pinned state, hover/focus actions and attachment chips: .tl-* in global.css
import { useDeleteTimelineEntry, usePinTimelineEntry } from '@/hooks/useTimeline'
import { ENTRY_TYPE_CONFIG } from '@/types/timeline'
import type { TimelineEntry as TEntry, Attachment } from '@/types/timeline'
import { formatDateTime, formatRelative, isImageMime } from '@/lib/utils'
import { useUIStore } from '@/stores/uiStore'
import apiClient from '@/lib/apiClient'
import { ImageLightbox } from '@/components/common/ImageLightbox'
import { PdfPreviewModal } from '@/components/common/PdfPreviewModal'
import { FaClock, FaImage, FaPaperclip, FaPen, FaThumbtack, FaTrashCan } from 'react-icons/fa6'
import { formatMinutes } from '@/lib/timeSpent'

interface TimelineEntryProps {
  entry: TEntry
  incidentId: string
  onEditRequest?: (entry: TEntry) => void
}

const DOT_STYLES: Record<string, { border: string }> = {
  detection:   { border: 'var(--red)' },
  analysis:    { border: 'var(--blue)' },
  containment: { border: 'var(--yellow)' },
  evidence:    { border: 'var(--purple)' },
  comms:       { border: 'var(--green)' },
  note:        { border: 'var(--text-muted)' },
  remediation: { border: 'var(--accent)' },
  recovery:    { border: 'var(--teal)' },
  validation:  { border: 'var(--indigo)' },
  decision:    { border: 'var(--pink)' },
  impact:      { border: 'var(--rose)' },
  closure:     { border: 'var(--text-secondary)' },
}

const BADGE_STYLES: Record<string, { bg: string; color: string }> = {
  detection:   { bg: 'var(--red-dim)',    color: 'var(--red)' },
  analysis:    { bg: 'var(--blue-dim)',   color: 'var(--blue)' },
  containment: { bg: 'var(--yellow-dim)', color: 'var(--yellow)' },
  evidence:    { bg: 'var(--purple-dim)', color: 'var(--purple)' },
  comms:       { bg: 'var(--green-dim)', color: 'var(--green)' },
  note:        { bg: 'var(--bg-elevated)', color: 'var(--text-muted)' },
  remediation: { bg: 'var(--accent-dim)', color: 'var(--accent)' },
  recovery:    { bg: 'var(--teal-dim)',   color: 'var(--teal)' },
  validation:  { bg: 'var(--indigo-dim)', color: 'var(--indigo)' },
  decision:    { bg: 'var(--pink-dim)',   color: 'var(--pink)' },
  impact:      { bg: 'var(--rose-dim)',   color: 'var(--rose)' },
  closure:     { bg: 'var(--bg-elevated)', color: 'var(--text-secondary)' },
}

export function TimelineEntryCard({ entry, incidentId, onEditRequest }: TimelineEntryProps) {
  const addToast = useUIStore((s) => s.addToast)
  const deleteEntry = useDeleteTimelineEntry(incidentId)
  const pinEntry = usePinTimelineEntry(incidentId)
  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null)
  const [pdfPreviewUrl, setPdfPreviewUrl] = useState<string | null>(null)
  const [loadingAttachmentId, setLoadingAttachmentId] = useState<string | null>(null)
  const closeLightbox = useCallback(() => setLightboxUrl(null), [])
  const closePdf = useCallback(() => setPdfPreviewUrl(null), [])

  const config = ENTRY_TYPE_CONFIG[entry.entry_type]
  const dotStyle = DOT_STYLES[entry.entry_type] ?? DOT_STYLES.note
  const badgeStyle = BADGE_STYLES[entry.entry_type] ?? BADGE_STYLES.note

  async function handleDelete() {
    if (!confirm('Delete this timeline entry?')) return
    try {
      await deleteEntry.mutateAsync(entry.id)
      addToast('Entry deleted', 'success')
    } catch {
      addToast('Failed to delete entry', 'error')
    }
  }

  async function handlePin() {
    try {
      await pinEntry.mutateAsync({ entryId: entry.id, pinned: !entry.is_pinned })
    } catch {
      addToast('Failed to pin entry', 'error')
    }
  }

  async function handleAttachmentClick(att: Attachment) {
    if (loadingAttachmentId) return
    setLoadingAttachmentId(att.id)
    try {
      const res = await apiClient.get<{ data: { url: string } }>(
        `/incidents/${incidentId}/attachments/${att.id}/url`
      )
      const url = res.data.data.url
      if (att.mime_type && isImageMime(att.mime_type)) {
        setLightboxUrl(url)
      } else if (att.mime_type === 'application/pdf') {
        setPdfPreviewUrl(url)
      } else {
        const a = document.createElement('a')
        a.href = url
        a.download = att.original_name
        document.body.appendChild(a)
        a.click()
        document.body.removeChild(a)
      }
    } catch {
      addToast('Failed to load attachment', 'error')
    } finally {
      setLoadingAttachmentId(null)
    }
  }

  return (
    <>
      <div
        id={`entry-${entry.id}`}
        className="tl-entry animate-slide-in"
        style={{ display: 'flex', gap: 16, marginBottom: 16, position: 'relative', scrollMarginTop: 16 }}
      >
        {/* Dot: the entry type, centred on the rail */}
        <div
          style={{
            width: 32,
            height: 32,
            borderRadius: '50%',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            flexShrink: 0,
            border: `1px solid ${dotStyle.border}`,
            background: 'var(--bg-surface)',
            marginTop: 8,
            zIndex: 1,
          }}
        >
          <config.icon size={14} aria-hidden="true" style={{ color: dotStyle.border }} />
        </div>

        {/* Card */}
        <div style={{ flex: 1, minWidth: 0 }}>
          <div
            className="tl-card"
            data-pinned={entry.is_pinned}
            style={{
              background: 'var(--bg-surface)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-card)',
              padding: 16,
            }}
          >
            {/* Header */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                marginBottom: 8,
                gap: 12,
                minHeight: 28,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 12, color: 'var(--text-muted)' }}>
                {/* Time */}
                <time
                  dateTime={entry.occurred_at}
                  style={{
                    fontFamily: 'var(--font-mono)',
                    fontVariantNumeric: 'tabular-nums',
                    fontSize: 12,
                    color: 'var(--text-secondary)',
                  }}
                >
                  {formatDateTime(entry.occurred_at)}
                </time>

                {/* Type badge */}
                <span
                  style={{
                    fontSize: 11,
                    fontWeight: 500,
                    padding: '2px 8px',
                    borderRadius: 'var(--radius-sm)',
                    background: badgeStyle.bg,
                    color: badgeStyle.color,
                  }}
                >
                  {config.label}
                </span>

                {/* Pin indicator */}
                {entry.is_pinned && (
                  <FaThumbtack size={12} aria-label="Pinned" style={{ color: 'var(--accent)' }} />
                )}

                {/* Author */}
                {entry.author_name && <span>by {entry.author_name}</span>}

                {/* Effort (#165) */}
                {entry.time_spent_minutes != null && (
                  <span
                    title="Time spent on this activity"
                    style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}
                  >
                    <FaClock size={11} aria-hidden="true" /> {formatMinutes(entry.time_spent_minutes)}
                  </span>
                )}

                {/* Source */}
                {entry.source && (
                  <span style={{ fontFamily: 'var(--font-mono)' }}>via {entry.source}</span>
                )}
              </div>

              {/* Actions: shown on hover and on keyboard focus */}
              <div className="tl-actions" style={{ display: 'flex', gap: 4 }}>
                {onEditRequest && (
                  <button
                    className="icon-btn"
                    onClick={() => onEditRequest(entry)}
                    aria-label="Edit entry"
                    title="Edit"
                  >
                    <FaPen size={14} aria-hidden="true" />
                  </button>
                )}
                <button
                  className="icon-btn"
                  onClick={handlePin}
                  aria-label={entry.is_pinned ? 'Unpin entry' : 'Pin entry'}
                  title={entry.is_pinned ? 'Unpin' : 'Pin'}
                >
                  <FaThumbtack size={14} aria-hidden="true" />
                </button>
                <button
                  className="icon-btn icon-btn-danger"
                  onClick={handleDelete}
                  aria-label="Delete entry"
                  title="Delete"
                >
                  <FaTrashCan size={14} aria-hidden="true" />
                </button>
              </div>
            </div>

            {/* Description */}
            <p
              style={{
                fontSize: 14,
                lineHeight: 1.6,
                color: 'var(--text-primary)',
                whiteSpace: 'pre-wrap',
                overflowWrap: 'anywhere',
              }}
            >
              {entry.description}
            </p>

            {/* Attachments */}
            {entry.attachments && entry.attachments.length > 0 && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 12 }}>
                {entry.attachments.map((att) => (
                  <button
                    key={att.id}
                    className="tl-attach-item"
                    style={{
                      cursor: loadingAttachmentId === att.id ? 'wait' : 'pointer',
                      opacity: loadingAttachmentId === att.id ? 0.6 : 1,
                    }}
                    onClick={() => handleAttachmentClick(att)}
                    disabled={loadingAttachmentId === att.id}
                  >
                    {att.mime_type && isImageMime(att.mime_type)
                      ? <FaImage size={12} aria-hidden="true" />
                      : <FaPaperclip size={12} aria-hidden="true" />}
                    {att.original_name}
                  </button>
                ))}
              </div>
            )}

            {/* Relative time */}
            <p style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 8 }} title={`Added ${formatDateTime(entry.created_at)}`}>
              {formatRelative(entry.created_at)}
            </p>
          </div>
        </div>
      </div>

      <ImageLightbox url={lightboxUrl} onClose={closeLightbox} />
      <PdfPreviewModal url={pdfPreviewUrl} onClose={closePdf} />

    </>
  )
}
