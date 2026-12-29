import { useEffect, useState } from 'react'
import { FaChevronDown, FaChevronUp, FaPlug } from 'react-icons/fa6'
import { ToggleSwitch } from '@/components/common/ToggleSwitch'
import { useCreateMcpClient, useDeleteMcpClient, useMcpSettings, useSaveMcpSettings } from '@/hooks/useMcp'
import type { McpSettings, McpVendor } from '@/hooks/useMcp'
import { getErrorMessage } from '@/lib/utils'
import { useUIStore } from '@/stores/uiStore'
import { McpConnections } from './McpConnections'
import { Field, SubCard } from './SettingsCard'
import { hintStyle } from './settingsCardStyles'

const VENDORS: { id: McpVendor; label: string; needs: string; steps: string[] }[] = [
  {
    id: 'claude',
    label: 'Claude',
    needs: 'claude.ai, Claude Desktop and mobile. Anthropic must reach IRDoc from the internet.',
    steps: [
      'On Team and Enterprise, an owner adds a custom connector in the organisation settings. Others add it under Settings → Connectors.',
      'Enter the address above and leave the client ID and secret empty.',
      'Each user clicks Connect and approves it in IRDoc.',
    ],
  },
  {
    id: 'chatgpt',
    label: 'ChatGPT',
    needs: 'Business, Enterprise or Edu. OpenAI must reach IRDoc from the internet.',
    steps: [
      'An admin turns on developer mode for the workspace.',
      'Create an app with the address above and choose OAuth as authentication.',
      'Publish it to the workspace. Each user connects it and approves it in IRDoc.',
    ],
  },
  {
    id: 'copilot',
    label: 'Microsoft Copilot',
    needs: 'Microsoft 365 Copilot or Copilot Studio. Microsoft must reach IRDoc from the internet.',
    steps: [
      'In Copilot Studio, add a tool of the type Model Context Protocol with the address above, OAuth 2.0 and Dynamic discovery.',
      'Where Microsoft asks for a client ID and secret, create them below.',
      'Each user signs in from Copilot and approves it in IRDoc.',
    ],
  },
  {
    id: 'local',
    label: 'Apps on the user\'s computer',
    needs: 'For example Claude Code. The app connects from the user\'s computer, so IRDoc does not have to be on the internet.',
    steps: ['In Claude Code, run the command below, then /mcp to sign in.'],
  },
]

const MIN_DAYS = 1
const MAX_DAYS = 90

const TEAMS_REDIRECT = 'https://teams.microsoft.com/api/platform/v1.0/oAuthRedirect'

function CopyField({ id, label, value, help }: { id: string; label: string; value: string; help?: string }) {
  const addToast = useUIStore((s) => s.addToast)
  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      addToast('Copied to clipboard', 'success')
    } catch {
      addToast('Failed to copy', 'error')
    }
  }
  return (
    <Field id={id} label={label} help={help}>
      <div style={{ display: 'flex', gap: 8 }}>
        <input id={id} type="text" className="form-input" value={value} readOnly style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }} />
        <button type="button" className="btn btn-ghost btn-sm" aria-label={`Copy ${label}`} onClick={copy}>Copy</button>
      </div>
    </Field>
  )
}

/** Client ID and secret for assistants that can't register themselves. */
function ManualClients({ settings }: { settings: McpSettings }) {
  const addToast = useUIStore((s) => s.addToast)
  const create = useCreateMcpClient()
  const remove = useDeleteMcpClient()
  const [name, setName] = useState('Microsoft 365 Copilot')
  const [redirectUri, setRedirectUri] = useState(TEAMS_REDIRECT)
  const [created, setCreated] = useState<{ client_id: string; client_secret: string } | null>(null)

  async function handleCreate() {
    try {
      setCreated(await create.mutateAsync({ vendor: 'copilot', name: name.trim(), redirect_uri: redirectUri.trim() }))
    } catch (err) {
      addToast(getErrorMessage(err, 'Failed to create the client'), 'error')
    }
  }

  async function handleDelete(clientId: string) {
    try {
      await remove.mutateAsync(clientId)
      if (created?.client_id === clientId) setCreated(null)
      addToast('Client deleted. Its connections have ended.', 'success')
    } catch (err) {
      addToast(getErrorMessage(err, 'Failed to delete the client'), 'error')
    }
  }

  return (
    <SubCard title="Client ID and secret for Microsoft Copilot">
      {settings.clients.map((c) => (
        <div key={c.client_id} style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <div style={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere' }}>
            <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }}>{c.name}</div>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>{c.client_id}</div>
          </div>
          <button type="button" className="btn btn-ghost btn-sm btn-ghost-danger" aria-label={`Delete ${c.name}`} onClick={() => handleDelete(c.client_id)} disabled={remove.isPending}>
            Delete
          </button>
        </div>
      ))}
      {created ? (
        <>
          <p role="status" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
            <strong>Copy the secret now.</strong> It is not shown again.
          </p>
          <CopyField id="mcp-client-id" label="Client ID" value={created.client_id} />
          <CopyField id="mcp-client-secret" label="Client secret" value={created.client_secret} />
          <CopyField id="mcp-authorization-url" label="Authorization URL" value={settings.authorization_url} />
          <CopyField id="mcp-token-url" label="Token URL and refresh URL" value={settings.token_url} />
          <CopyField id="mcp-scopes" label="Scopes" value={settings.scopes} />
          <button type="button" className="btn btn-ghost btn-sm" style={{ alignSelf: 'flex-end' }} onClick={() => setCreated(null)}>Done</button>
        </>
      ) : (
        <>
          <Field id="mcp-client-name" label="Name" help="Your users see it when they approve the connection.">
            <input id="mcp-client-name" type="text" className="form-input" maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field id="mcp-client-redirect" label="Redirect address" help="Filled in for Microsoft 365 Copilot. If Copilot Studio shows another callback URL, enter that one.">
            <input id="mcp-client-redirect" type="text" className="form-input" value={redirectUri} onChange={(e) => setRedirectUri(e.target.value)} spellCheck={false} />
          </Field>
          <button type="button" className="btn btn-ghost btn-sm" style={{ alignSelf: 'flex-start' }} onClick={handleCreate} disabled={create.isPending || !name.trim() || !redirectUri.trim()}>
            Create client
          </button>
        </>
      )}
    </SubCard>
  )
}

/** Lets the company's own AI assistants use IRDoc, through MCP (#209). */
export function McpSection() {
  const addToast = useUIStore((s) => s.addToast)
  const { data: settings } = useMcpSettings()
  const save = useSaveMcpSettings()
  const [expanded, setExpanded] = useState(false)
  const [enabled, setEnabled] = useState(false)
  const [vendors, setVendors] = useState<McpVendor[]>([])
  const [days, setDays] = useState('30')
  const [allowWrite, setAllowWrite] = useState(true)

  // Only when the saved values change, not when a connection appears
  const saved = settings
    ? JSON.stringify([settings.enabled, [...settings.vendors].sort(), settings.connection_days, settings.allow_write])
    : null
  useEffect(() => {
    if (!saved) return
    const [savedEnabled, savedVendors, savedDays, savedWrite] = JSON.parse(saved) as [boolean, McpVendor[], number, boolean]
    setEnabled(savedEnabled)
    setVendors(savedVendors)
    setDays(String(savedDays))
    setAllowWrite(savedWrite)
  }, [saved])

  if (!settings) return null
  const dayCount = Number(days)
  const daysValid = Number.isInteger(dayCount) && dayCount >= MIN_DAYS && dayCount <= MAX_DAYS
  const changed = saved !== JSON.stringify([enabled, [...vendors].sort(), dayCount, allowWrite])
  const shortening = daysValid && dayCount < settings.connection_days && settings.connections.length > 0
  const ending = settings.enabled && (!enabled || settings.vendors.some((v) => !vendors.includes(v))) && settings.connections.length > 0

  async function handleSave() {
    try {
      await save.mutateAsync({ enabled, vendors, connection_days: dayCount, allow_write: allowWrite })
      addToast('AI assistant settings saved', 'success')
    } catch (err) {
      addToast(getErrorMessage(err, 'Failed to save the AI assistant settings'), 'error')
    }
  }

  return (
    <div id="mcp-section" style={{ marginTop: -16, marginBottom: 32 }}>
      <div style={{ background: 'var(--bg-surface)', border: `1px solid ${enabled ? 'var(--accent)' : 'var(--border)'}`, borderRadius: 12, overflow: 'hidden' }}>
        <div style={{ padding: '16px 20px', display: 'flex', alignItems: 'center', gap: 14 }}>
          <div style={{ width: 40, height: 40, borderRadius: 10, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--bg-elevated)', flexShrink: 0 }}>
            <FaPlug size={16} aria-hidden="true" style={{ color: 'var(--text-secondary)' }} />
          </div>
          <div style={{ flex: 1 }}>
            <p style={{ fontSize: 14, fontWeight: 600, color: 'var(--text-primary)' }}>AI assistants (MCP)</p>
            <p style={{ fontSize: 11, color: 'var(--text-muted)' }}>Use IRDoc from Claude, ChatGPT or Copilot, with the subscription you already have</p>
          </div>
          <ToggleSwitch
            checked={enabled}
            disabled={!!settings.unavailable_reason && !enabled}
            onChange={(v) => { setEnabled(v); setExpanded(true) }}
            ariaLabel="Allow AI assistants"
          />
        </div>
        <div style={{ padding: '0 20px 14px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
          <span style={{ fontSize: 11, color: settings.enabled && !settings.unavailable_reason ? 'var(--green)' : 'var(--text-muted)' }}>
            {settings.unavailable_reason
              ?? (settings.enabled
                ? `Enabled - ${VENDORS.filter((v) => settings.vendors.includes(v.id)).map((v) => v.label).join(', ')}`
                : 'Disabled')}
          </span>
          <button type="button" className="btn btn-ghost btn-sm" style={{ fontSize: 11, padding: '2px 10px' }} aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}>
            {expanded ? <>Collapse <FaChevronUp size={10} aria-hidden="true" /></> : <>Configure <FaChevronDown size={10} aria-hidden="true" /></>}
          </button>
        </div>

        {expanded && (
          <div style={{ borderTop: '1px solid var(--border)', padding: 20 }}>
            <SubCard title="Allowed assistants">
              <p style={{ fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.6 }}>
                Every user connects their own assistant and approves it in IRDoc. It can read the incidents that user can
                see, and save AI texts if they allow it. The incident data it reads goes to the assistant&apos;s provider.
                Every call is in the audit log.
              </p>
              {VENDORS.map((v) => (
                <label key={v.id} style={{ display: 'flex', gap: 10, alignItems: 'flex-start', cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={vendors.includes(v.id)}
                    onChange={(e) => setVendors((prev) => (e.target.checked ? [...prev, v.id] : prev.filter((id) => id !== v.id)))}
                    style={{ marginTop: 3 }}
                  />
                  <span>
                    <span style={{ display: 'block', fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }}>{v.label}</span>
                    <span style={{ ...hintStyle, display: 'block', marginTop: 0 }}>{v.needs}</span>
                  </span>
                </label>
              ))}
              <Field
                id="mcp-connection-days"
                label="Approve again after (days)"
                help={`From ${MIN_DAYS} to ${MAX_DAYS} days. Then the user approves the assistant again. Independent of the sign-in session: an assistant's own access lasts at most an hour and ends with Sign out everywhere.`}
              >
                <input
                  id="mcp-connection-days" type="number" className="form-input" style={{ maxWidth: 120 }}
                  min={MIN_DAYS} max={MAX_DAYS} step={1} value={days} onChange={(e) => setDays(e.target.value)}
                  aria-invalid={!daysValid}
                />
              </Field>
              <label style={{ display: 'flex', gap: 10, alignItems: 'flex-start', cursor: 'pointer' }}>
                <input type="checkbox" checked={allowWrite} onChange={(e) => setAllowWrite(e.target.checked)} style={{ marginTop: 3 }} />
                <span>
                  <span style={{ display: 'block', fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }}>Assistants may save to IRDoc</span>
                  <span style={{ ...hintStyle, display: 'block', marginTop: 0 }}>
                    AI summaries, AI recommendations and AI-assisted reports, for Analysts and higher. Off: assistants can only
                    read, also those already connected, and users are not asked.
                  </span>
                </span>
              </label>
              {ending && (
                <p role="alert" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                  Saving ends the connections of the assistants you switched off.
                </p>
              )}
              {shortening && (
                <p role="alert" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                  Existing connections end at most {dayCount} {dayCount === 1 ? 'day' : 'days'} after they were approved.
                </p>
              )}
              <button
                type="button" className="btn btn-accent btn-sm" style={{ alignSelf: 'flex-end' }} onClick={handleSave}
                disabled={save.isPending || !changed || !daysValid || (enabled && vendors.length === 0)}
              >
                {save.isPending ? 'Saving…' : 'Save'}
              </button>
            </SubCard>

            {settings.enabled && (
              <>
                <SubCard title="Set up">
                  <CopyField id="mcp-url" label="Address for the assistant" value={settings.server_url} />
                  {VENDORS.filter((v) => settings.vendors.includes(v.id)).map((v) => (
                    <details key={v.id}>
                      <summary style={{ fontSize: 13, color: 'var(--text-primary)', cursor: 'pointer' }}>{v.label}</summary>
                      <ol style={{ margin: '8px 0 0', paddingLeft: 20, listStyle: 'decimal', fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.7 }}>
                        {v.steps.map((step) => <li key={step}>{step}</li>)}
                      </ol>
                      {v.id === 'local' && (
                        <div style={{ marginTop: 8 }}>
                          <CopyField id="mcp-command" label="Claude Code command" value={`claude mcp add --transport http irdoc ${settings.server_url}`} />
                        </div>
                      )}
                    </details>
                  ))}
                </SubCard>
                {settings.vendors.includes('copilot') && <ManualClients settings={settings} />}
                <SubCard title={`Active connections (${settings.connections.length})`}>
                  {settings.connections.length
                    ? <McpConnections connections={settings.connections} asAdmin />
                    : <p style={{ ...hintStyle, marginTop: 0 }}>Nobody has connected an assistant yet.</p>}
                </SubCard>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
