/**
 * /report-templates - lists all system + org templates.
 * Clicking Edit opens the builder for org templates.
 * System templates can be cloned.
 */
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  useReportTemplates,
  useCloneReportTemplate,
  useDeleteReportTemplate,
  useCreateReportTemplate,
  useToggleAiAutoGenerate,
  useToggleHideReportTemplate,
} from '@/hooks/useReportTemplates'
import { DESTINATION_OPTIONS } from '@/types/report'
import { AI_DISABLED_HINT, useAiStatus } from '@/hooks/useAiConfig'
import { Modal } from '@/components/common/Modal'
import { AppShell } from '@/components/layout/AppShell'
import type { IconType } from 'react-icons'
import { FaChartColumn, FaClipboardList, FaMicroscope, FaPen, FaPlus, FaScaleBalanced } from 'react-icons/fa6'
import { Icon } from '@/components/common/Icon'

const TEMPLATE_ICONS: Record<string, IconType> = {
  management: FaChartColumn,
  analyst: FaMicroscope,
  legal: FaScaleBalanced,
  custom: FaPen,
}

export default function ReportTemplateListPage() {
  const navigate = useNavigate()
  const { data: templates = [], isLoading } = useReportTemplates()
  const cloneTemplate = useCloneReportTemplate()
  const deleteTemplate = useDeleteReportTemplate()
  const createTemplate = useCreateReportTemplate()
  const toggleAi = useToggleAiAutoGenerate()
  const { disabled: aiDisabled } = useAiStatus()
  const toggleHide = useToggleHideReportTemplate()

  const [showNew, setShowNew] = useState(false)
  const [newName, setNewName] = useState('')
  const [newDest, setNewDest] = useState('custom')

  const handleCreate = async () => {
    if (!newName.trim()) return
    const t = await createTemplate.mutateAsync({
      name: newName.trim(),
      destination: newDest,
      schema_json: [],
    })
    setShowNew(false)
    setNewName('')
    navigate(`/report-templates/${t.id}`)
  }

  const systemTemplates = templates.filter((t) => t.is_system)
  const orgTemplates = templates.filter((t) => !t.is_system)

  return (
    <AppShell>
    <div style={{ padding: '24px 32px 32px', overflowY: 'auto', flex: 1 }}>
    <div style={{ maxWidth: 1120 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 24 }}>
        <div>
          <h1 style={{ fontSize: 20, fontWeight: 600, color: 'var(--text-primary)', fontFamily: 'var(--font-sans)', marginBottom: 4 }}>
            Report templates
          </h1>
          <p style={{ fontSize: '13px', color: 'var(--text-muted)' }}>
            Build custom templates or clone the system defaults to customise.
          </p>
        </div>
        <div style={{ display: 'flex', gap: '8px' }}>
          <button className="btn btn-accent btn-sm" onClick={() => setShowNew(true)}>
            <FaPlus size={12} aria-hidden="true" />
            New template
          </button>
        </div>
      </div>

      {/* System Templates */}
      <section style={{ marginBottom: '32px' }}>
        <h2 style={{ fontSize: 14, fontWeight: 600, color: 'var(--text-primary)', marginBottom: 12 }}>
          System templates
        </h2>
        {isLoading ? (
          <div style={{ color: 'var(--text-muted)', fontSize: '13px' }}>Loading…</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            {systemTemplates.map((t) => (
              <div
                key={t.id}
                style={{
                  background: 'var(--bg-surface)',
                  border: '1px solid var(--border)',
                  borderRadius: 'var(--radius-card)',
                  padding: '12px 16px',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 16,
                }}
              >
                <Icon icon={TEMPLATE_ICONS[t.destination] ?? FaClipboardList} size={18} style={{ color: 'var(--text-muted)' }} />
                <div style={{ flex: 1 }}>
                  <div style={{ fontSize: 14, fontWeight: 500, color: 'var(--text-primary)' }}>
                    {t.name}
                    <span className="chip chip-muted" style={{ marginLeft: 8 }}>SYSTEM</span>
                    {t.is_hidden && (
                      <span className="chip chip-muted" style={{ marginLeft: 4 }}>HIDDEN</span>
                    )}
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 4 }}>
                    <span style={{ textTransform: 'capitalize' }}>{t.destination}</span> · {t.schema_json.length} blocks
                  </div>
                </div>
                <div style={{ display: 'flex', gap: '6px' }}>
                  <button
                    className="btn btn-ghost btn-sm"
                                        onClick={() => toggleHide.mutate({ templateId: t.id, hidden: !t.is_hidden })}
                    disabled={toggleHide.isPending}
                    title={t.is_hidden ? 'Restore to Reports tab' : 'Hide from Reports tab'}
                  >
                    {t.is_hidden ? 'Unhide' : 'Hide'}
                  </button>
                  <button
                    className="btn btn-ghost btn-sm"
                    onClick={() => cloneTemplate.mutate(t.id)}
                    disabled={cloneTemplate.isPending}
                  >
                    Clone
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Org Templates */}
      <section>
        <h2 style={{ fontSize: 14, fontWeight: 600, color: 'var(--text-primary)', marginBottom: 12 }}>
          My templates
        </h2>
        {orgTemplates.length === 0 ? (
          <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>
            No custom templates yet. Clone a system template or create a new one.
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            {orgTemplates.map((t) => (
              <div
                key={t.id}
                style={{
                  background: 'var(--bg-surface)',
                  border: '1px solid var(--border)',
                  borderRadius: 'var(--radius-card)',
                  padding: '12px 16px',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 16,
                }}
              >
                <Icon icon={TEMPLATE_ICONS[t.destination] ?? FaClipboardList} size={18} style={{ color: 'var(--text-muted)' }} />
                <div style={{ flex: 1 }}>
                  <div style={{ fontSize: 14, fontWeight: 500, color: 'var(--text-primary)', display: 'flex', alignItems: 'center', gap: 8 }}>
                    {t.name}
                    {t.ai_auto_generate && (
                      <span className="chip chip-blue">AI</span>
                    )}
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 4 }}>
                    <span style={{ textTransform: 'capitalize' }}>{t.destination}</span> · {t.schema_json.length} blocks
                  </div>
                </div>
                <div style={{ display: 'flex', gap: '6px', alignItems: 'center' }}>
                  <button
                    className="btn btn-ghost btn-sm"
                    aria-pressed={t.ai_auto_generate}
                    title={aiDisabled ? AI_DISABLED_HINT : t.ai_auto_generate ? 'AI auto-generate ON - click to disable' : 'AI auto-generate OFF - click to enable'}
                    onClick={() => toggleAi.mutate({ templateId: t.id, enabled: !t.ai_auto_generate })}
                    disabled={toggleAi.isPending || aiDisabled}
                  >
                    AI {t.ai_auto_generate ? 'on' : 'off'}
                  </button>
                  <button
                    className="btn btn-ghost btn-sm"
                    onClick={() => navigate(`/report-templates/${t.id}`)}
                  >
                    Edit
                  </button>
                  <button
                    className="btn btn-ghost btn-sm"
                    onClick={() => cloneTemplate.mutate(t.id)}
                    disabled={cloneTemplate.isPending}
                  >
                    Clone
                  </button>
                  <button
                    className="btn btn-ghost btn-sm btn-ghost-danger"
                    onClick={() => {
                      if (confirm(`Delete "${t.name}"?`)) deleteTemplate.mutate(t.id)
                    }}
                  >
                    Delete
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>

      {/* New template modal */}
      {showNew && (
        <Modal title="New report template" onClose={() => setShowNew(false)} size="sm">
          <div style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}>
            <div>
              <label className="form-label" style={{ display: 'block', marginBottom: '6px' }}>Template name</label>
              <input
                autoFocus
                className="form-input"
                style={{ width: '100%' }}
                placeholder="e.g. Executive Summary"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') handleCreate() }}
              />
            </div>
            <div>
              <label className="form-label" style={{ display: 'block', marginBottom: '6px' }}>Destination</label>
              <div className="select-wrap">
                <select
                  className="form-input"
                  value={newDest}
                  onChange={(e) => setNewDest(e.target.value)}
                >
                  {DESTINATION_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>{o.label}</option>
                  ))}
                </select>
              </div>
            </div>
            <div style={{ display: 'flex', gap: '8px', justifyContent: 'flex-end' }}>
              <button className="btn btn-ghost" onClick={() => setShowNew(false)}>Cancel</button>
              <button
                className="btn btn-accent"
                onClick={handleCreate}
                disabled={!newName.trim() || createTemplate.isPending}
              >
                {createTemplate.isPending ? 'Creating…' : 'Create and edit'}
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
    </AppShell>
  )
}
