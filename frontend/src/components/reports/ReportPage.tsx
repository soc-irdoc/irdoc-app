import { useState, useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useReportTemplates } from '@/hooks/useReportTemplates'
import { useReports, useDeleteReport, useDownloadReport, useGenerateReport } from '@/hooks/useReports'
import { useUIStore } from '@/stores/uiStore'
import { useAiConfig, useAiStatus } from '@/hooks/useAiConfig'
import { useIntegrations } from '@/hooks/useIntegrations'
import { Report, FORMAT_LABELS } from '@/types/report'
import { formatRelative, getErrorMessage } from '@/lib/utils'
import { getSocket } from '@/lib/websocket'
import type { IconType } from 'react-icons'
import {
  FaArrowUpRightFromSquare, FaArrowsRotate, FaCircleCheck, FaClipboardList, FaDownload, FaFileLines,
  FaHourglassHalf, FaRobot, FaTriangleExclamation,
} from 'react-icons/fa6'
import { BrandSharePoint } from '@/components/icons/brandIcons'
import { Icon } from '@/components/common/Icon'

interface Props {
  incidentId: string
  incidentUpdatedAt?: string
}

const STATUS_CHIP: Record<string, string> = {
  pending: 'chip chip-muted',
  generating: 'chip chip-blue',
  ready: 'chip chip-green',
  failed: 'chip chip-red',
}

function AiBanner({ reports }: { reports: Report[] }) {
  const { data: aiConfig } = useAiConfig()
  if (!aiConfig?.is_enabled) return null

  const aiReports = reports.filter((r) => r.is_ai_assisted)
  const isGenerating = aiReports.some((r) => r.status === 'pending' || r.status === 'generating')
  const latestReady = aiReports.find((r) => r.status === 'ready')
  const latestFailed = !isGenerating && !latestReady && aiReports.find((r) => r.status === 'failed')

  let bg = 'var(--bg-surface)'
  let border = 'var(--border)'
  let icon: IconType = FaRobot
  let iconColor = 'var(--text-muted)'
  let text: React.ReactNode = null

  if (isGenerating) {
    bg = 'color-mix(in srgb, var(--blue) 6%, transparent)'
    border = 'color-mix(in srgb, var(--blue) 35%, transparent)'
    icon = FaHourglassHalf
    iconColor = 'var(--blue)'
    text = <span style={{ color: 'var(--text-secondary)' }}>AI is generating a new report version…</span>
  } else if (latestReady) {
    bg = 'color-mix(in srgb, var(--green) 6%, transparent)'
    border = 'color-mix(in srgb, var(--green) 35%, transparent)'
    icon = FaCircleCheck
    iconColor = 'var(--green)'
    text = (
      <span style={{ color: 'var(--text-secondary)' }}>
        AI report is current.{' '}
        <span style={{ color: 'var(--text-muted)' }}>
          Last generated: {formatRelative(latestReady.generated_at ?? latestReady.created_at)} (v{latestReady.version_number})
        </span>
      </span>
    )
  } else if (latestFailed) {
    bg = 'color-mix(in srgb, var(--red) 6%, transparent)'
    border = 'color-mix(in srgb, var(--red) 35%, transparent)'
    icon = FaTriangleExclamation
    iconColor = 'var(--red)'
    text = <span style={{ color: 'var(--red)' }}>AI report generation failed. It will retry on the next incident update.</span>
  } else {
    text = (
      <span style={{ color: 'var(--text-muted)' }}>
        AI is enabled. Generate a report from a template with AI on to get the first AI text.
      </span>
    )
  }

  return (
    <div style={{
      background: bg,
      border: `1px solid ${border}`,
      borderRadius: 'var(--radius-control)',
      padding: '12px 16px',
      marginBottom: 24,
      display: 'flex',
      alignItems: 'center',
      gap: 12,
      fontSize: 13,
    }}>
      <Icon icon={icon} size={16} style={{ flexShrink: 0, color: iconColor }} />
      <div style={{ flex: 1 }}>
        <strong style={{ color: 'var(--text-primary)', fontSize: 13, fontWeight: 500 }}>AI report assistant </strong>
        {text}
      </div>
      <span style={{ fontSize: 11, color: 'var(--text-muted)', flexShrink: 0, fontFamily: 'var(--font-mono)' }}>
        {aiConfig.model_name}
      </span>
    </div>
  )
}

function SharePointBanner({ reports, incidentUpdatedAt }: { reports: Report[], incidentUpdatedAt?: string }) {
  const { data: integrations = [] } = useIntegrations()
  const spEnabled = integrations.find((i) => i.name === 'sharepoint')?.is_enabled ?? false
  if (!spEnabled) return null

  const syncedReports = reports.filter((r) => r.sharepoint_url)
  const lastSynced = [...syncedReports].sort(
    (a, b) => new Date(b.generated_at ?? b.created_at).getTime() - new Date(a.generated_at ?? a.created_at).getTime()
  )[0] ?? null

  const hasPendingChanges =
    lastSynced != null &&
    incidentUpdatedAt != null &&
    new Date(incidentUpdatedAt) > new Date(lastSynced.generated_at ?? lastSynced.created_at)

  let bg = 'var(--bg-surface)'
  let border = 'var(--border)'
  let icon: IconType = BrandSharePoint
  let iconColor = 'var(--text-muted)'
  let text: React.ReactNode

  if (!lastSynced) {
    text = (
      <span style={{ color: 'var(--text-muted)' }}>
        SharePoint sync active. Reports will be pushed automatically after each update.
      </span>
    )
  } else if (hasPendingChanges) {
    bg = 'color-mix(in srgb, var(--yellow) 6%, transparent)'
    border = 'color-mix(in srgb, var(--yellow) 35%, transparent)'
    icon = FaArrowsRotate
    iconColor = 'var(--yellow)'
    text = (
      <span style={{ color: 'var(--text-secondary)' }}>
        SharePoint sync active.{' '}
        <span style={{ color: 'var(--text-muted)' }}>
          Last synced: {formatRelative(lastSynced.generated_at ?? lastSynced.created_at)} - incident has changes, sync pending.
        </span>
      </span>
    )
  } else {
    bg = 'color-mix(in srgb, var(--green) 6%, transparent)'
    border = 'color-mix(in srgb, var(--green) 35%, transparent)'
    icon = FaCircleCheck
    iconColor = 'var(--green)'
    text = (
      <span style={{ color: 'var(--text-secondary)' }}>
        SharePoint sync active.{' '}
        <span style={{ color: 'var(--text-muted)' }}>
          Last synced: {formatRelative(lastSynced.generated_at ?? lastSynced.created_at)} - report is current.
        </span>
      </span>
    )
  }

  return (
    <div style={{
      background: bg,
      border: `1px solid ${border}`,
      borderRadius: 'var(--radius-control)',
      padding: '12px 16px',
      marginBottom: 24,
      display: 'flex',
      alignItems: 'center',
      gap: 12,
      fontSize: 13,
    }}>
      <Icon icon={icon} size={16} style={{ flexShrink: 0, color: iconColor }} />
      <div style={{ flex: 1 }}>
        <strong style={{ color: 'var(--text-primary)', fontSize: 13, fontWeight: 500 }}>SharePoint sync </strong>
        {text}
      </div>
    </div>
  )
}

export default function ReportPage({ incidentId, incidentUpdatedAt }: Props) {
  const qc = useQueryClient()
  const addToast = useUIStore((s) => s.addToast)

  const { data: reportTemplates = [], isLoading: loadingTemplates } = useReportTemplates()
  const { data: reports = [], isLoading: loadingReports } = useReports(incidentId)
  const generateReport = useGenerateReport(incidentId)
  const { enabled: aiEnabled } = useAiStatus()
  const deleteReport = useDeleteReport(incidentId)
  const downloadReport = useDownloadReport()

  const [generatingFor, setGeneratingFor] = useState<string | null>(null)

  // Reports only store the template id; fall back to the report type for
  // older reports and for templates that have since been deleted.
  // report_type is always "pdf" (the format), never a template name (#141).
  const reportTemplateName = (r: { report_template_id: string | null }) =>
    r.report_template_id
      ? reportTemplates.find((t) => t.id === r.report_template_id)?.name
        ?? (loadingTemplates ? '…' : 'Deleted template')
      : 'Base template'

  // Listen for report:ready and report:sharepoint_synced WebSocket events
  useEffect(() => {
    const socket = getSocket()
    if (!socket) return
    const handler = () => qc.invalidateQueries({ queryKey: ['reports', incidentId] })
    socket.on('report:ready', handler)
    socket.on('report:sharepoint_synced', handler)
    return () => {
      socket.off('report:ready', handler)
      socket.off('report:sharepoint_synced', handler)
    }
  }, [incidentId, qc])

  const handleGenerate = async (templateId: string | null, includeAi = false) => {
    const key = templateId ?? '__base__'
    setGeneratingFor(key)
    try {
      await generateReport.mutateAsync({
        format: 'pdf',
        report_template_id: templateId ?? undefined,
        classification: 'confidential',
        include_ai: includeAi,
      })
      addToast('Report generation started', 'success')
    } catch (err) {
      addToast(getErrorMessage(err, 'Failed to start report generation'), 'error')
    } finally {
      setGeneratingFor(null)
    }
  }

  const handleDownload = (report: Report) => {
    const filename = `report_${report.id.slice(0, 8)}.pdf`
    downloadReport.mutate({ reportId: report.id, filename })
  }

  // Sort: default first, then alphabetical; exclude hidden templates
  const sortedTemplates = [...reportTemplates]
    .filter((t) => !t.is_hidden)
    .sort((a, b) => {
      if (b.is_default !== a.is_default) return b.is_default ? 1 : -1
      return a.name.localeCompare(b.name)
    })

  return (
    <div style={{ flex: 1, overflowY: 'auto', padding: 24 }}>
      {/* Header */}
      <div style={{ marginBottom: '24px' }}>
        {/* Same header as the other incident tabs (Summary, Timeline, IOCs) - #144 */}
        <h2 style={{ fontSize: 18, fontWeight: 600, color: 'var(--text-primary)', marginBottom: 4 }}>
          Reports
        </h2>
        <p style={{ fontSize: '13px', color: 'var(--text-muted)', lineHeight: 1.5 }}>
          Generate PDF incident reports using your report templates.
          Build and manage templates in <strong style={{ fontWeight: 500, color: 'var(--text-secondary)' }}>Report templates</strong> under Management.
        </p>
      </div>

      {/* Report Templates */}
      <section style={{ marginBottom: 32 }}>
        <h3 style={{ fontSize: 14, fontWeight: 600, color: 'var(--text-primary)', marginBottom: 12 }}>
          Generate a report
        </h3>

        {loadingTemplates ? (
          <div style={{ color: 'var(--text-muted)', fontSize: '13px' }}>Loading templates…</div>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(180px, 1fr))', gap: '12px' }}>
            {/* Base template card - always shown */}
            <div style={{
              background: 'var(--bg-surface)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-card)',
              padding: 16,
              display: 'flex',
              flexDirection: 'column',
              gap: '8px',
            }}>
              <FaFileLines size={18} aria-hidden="true" style={{ color: 'var(--text-muted)' }} />
              <div>
                <div style={{ fontSize: '13px', fontWeight: 600, color: 'var(--text-primary)' }}>
                  Base template
                </div>
                <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 4 }}>
                  Built-in scaffold
                </div>
              </div>
              <button
                className="btn btn-ghost btn-sm"
                style={{ marginTop: 'auto', justifyContent: 'center' }}
                disabled={generatingFor === '__base__'}
                onClick={() => handleGenerate(null)}
              >
                {generatingFor === '__base__' ? 'Starting…' : 'Generate PDF'}
              </button>
            </div>

            {/* Custom report templates */}
            {sortedTemplates.map((t) => (
              <div
                key={t.id}
                style={{
                  background: 'var(--bg-surface)',
                  border: '1px solid var(--border)',
                  borderRadius: 'var(--radius-card)',
                  padding: 16,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '8px',
                }}
              >
                {t.logo_data_uri ? (
                  <img
                    src={t.logo_data_uri}
                    alt=""
                    style={{ height: '32px', width: 'auto', objectFit: 'contain', alignSelf: 'flex-start' }}
                  />
                ) : (
                  <FaClipboardList size={18} aria-hidden="true" style={{ color: 'var(--text-muted)' }} />
                )}
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    <span style={{ fontSize: '13px', fontWeight: 600, color: 'var(--text-primary)' }}>
                      {t.name}
                    </span>
                    {t.is_default && (
                      <span className="chip chip-muted">DEFAULT</span>
                    )}
                  </div>
                  {t.description && (
                    <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 4 }}>
                      {t.description}
                    </div>
                  )}
                </div>
                <button
                  className={`btn btn-sm ${t.is_default ? 'btn-accent' : 'btn-ghost'}`}
                  style={{ marginTop: 'auto', justifyContent: 'center' }}
                  disabled={generatingFor === t.id}
                  onClick={() => handleGenerate(t.id, t.ai_auto_generate && aiEnabled)}
                >
                  {generatingFor === t.id ? 'Starting…' : 'Generate PDF'}
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* AI Report Banner */}
      <AiBanner reports={reports} />

      {/* SharePoint Sync Banner */}
      <SharePointBanner reports={reports} incidentUpdatedAt={incidentUpdatedAt} />

      {/* Generated Reports */}
      <section>
        <h3 style={{ fontSize: 14, fontWeight: 600, color: 'var(--text-primary)', marginBottom: 12 }}>
          Generated reports
        </h3>

        {loadingReports ? (
          <div style={{ color: 'var(--text-muted)', fontSize: '13px' }}>Loading…</div>
        ) : reports.length === 0 ? (
          <div style={{
            padding: '32px 20px',
            textAlign: 'center',
            border: '1px solid var(--border)',
            borderRadius: 'var(--radius-card)',
            color: 'var(--text-muted)',
            fontSize: 13,
          }}>
            No reports generated yet for this incident.
          </div>
        ) : (
          <div className="data-table" style={{ overflow: 'hidden' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse' }}>
              <thead>
                <tr style={{ background: 'var(--bg-surface)', borderBottom: '1px solid var(--border)' }}>
                  {['Template', 'Format', 'Version', 'Status', 'Generated', ''].map((h) => (
                    <th
                      key={h}
                      style={{
                        padding: '10px 16px',
                        textAlign: 'left',
                        fontSize: 12,
                        fontWeight: 500,
                        color: 'var(--text-muted)',
                      }}
                    >
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {reports.map((r) => (
                  <tr key={r.id} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                    <td style={{ padding: '10px 14px', fontSize: '13px', color: 'var(--text-primary)', fontWeight: 500 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                        {reportTemplateName(r)}
                        {r.is_ai_assisted && (
                          <span className="chip chip-blue">AI</span>
                        )}
                      </div>
                    </td>
                    <td style={{ padding: '10px 14px', fontSize: '12px', color: 'var(--text-secondary)' }}>
                      {FORMAT_LABELS[r.format as keyof typeof FORMAT_LABELS] ?? r.format}
                    </td>
                    <td style={{ padding: '10px 14px', fontSize: 12, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)', fontVariantNumeric: 'tabular-nums' }}>
                      v{r.version_number}
                    </td>
                    <td style={{ padding: '10px 14px' }}>
                      <span className={STATUS_CHIP[r.status] ?? 'chip chip-muted'} style={{ fontSize: '11px' }}>
                        {r.status === 'generating' && <FaHourglassHalf size={10} aria-hidden="true" style={{ marginRight: '4px', verticalAlign: '-0.125em' }} />}
                        {r.status}
                      </span>
                    </td>
                    <td style={{ padding: '10px 14px', fontSize: '12px', color: 'var(--text-muted)' }}>
                      {r.generated_at ? formatRelative(r.generated_at) : '-'}
                    </td>
                    <td style={{ padding: '10px 14px' }}>
                      <div style={{ display: 'flex', gap: '6px', justifyContent: 'flex-end' }}>
                        {r.status === 'ready' && r.sharepoint_url && (
                          <a
                            href={r.sharepoint_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="btn btn-ghost btn-sm"
                          >
                            <FaArrowUpRightFromSquare size={14} aria-hidden="true" style={{ verticalAlign: 'middle', marginRight: 4 }} />Access report
                          </a>
                        )}
                        {r.status === 'ready' && !r.sharepoint_url && (
                          <button
                            className="btn btn-ghost btn-sm"
                            onClick={() => handleDownload(r)}
                            disabled={downloadReport.isPending}
                          >
                            <FaDownload size={11} aria-hidden="true" /> Download
                          </button>
                        )}
                        {r.status === 'failed' && r.error_message && (
                          <span
                            style={{ fontSize: '11px', color: 'var(--status-red)', alignSelf: 'center', maxWidth: 240, wordBreak: 'break-word' }}
                            title={r.error_message}
                          >
                            <FaTriangleExclamation size={11} aria-hidden="true" style={{ verticalAlign: '-0.125em', marginRight: 4 }} />{r.error_message.length > 120 ? r.error_message.slice(0, 120) + '…' : r.error_message}
                          </span>
                        )}
                        <button
                          className="btn btn-ghost btn-sm"
                          style={{ color: 'var(--status-red)' }}
                          onClick={() => { if (confirm('Delete this report?')) deleteReport.mutate(r.id) }}
                        >
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
