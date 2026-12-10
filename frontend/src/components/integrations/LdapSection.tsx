import { useEffect, useState } from 'react'
import { FaBuildingUser, FaCheck, FaChevronDown, FaChevronUp, FaXmark } from 'react-icons/fa6'
import { ToggleSwitch } from '@/components/common/ToggleSwitch'
import { useLDAPConfig, useTestLDAPConnection, useUpdateLDAPConfig } from '@/hooks/useAdmin'
import { getErrorMessage } from '@/lib/utils'
import { useUIStore } from '@/stores/uiStore'
import type { LDAPConfig, LDAPSettings, LDAPTestResult } from '@/types/admin'
import { RoleMappingsEditor, RoleOptions } from './RoleMappingsEditor'
import { mappingsToObject, mappingsToRows, sameMappings, type RoleMapping } from './roleMappings'

type Preset = LDAPSettings['preset']

const PRESETS: Record<Preset, Pick<LDAPSettings, 'user_filter' | 'email_attribute' | 'name_attribute' | 'id_attribute'>> = {
  ad: {
    user_filter: '(&(objectCategory=person)(objectClass=user)(|(sAMAccountName={username})(userPrincipalName={username})(mail={username})))',
    email_attribute: 'mail',
    name_attribute: 'displayName',
    id_attribute: 'objectGUID',
  },
  openldap: {
    user_filter: '(&(objectClass=inetOrgPerson)(|(uid={username})(mail={username})))',
    email_attribute: 'mail',
    name_attribute: 'cn',
    id_attribute: 'entryUUID',
  },
}

/** What is typed in, except the password, the mappings and the on/off switch. */
interface Form {
  preset: Preset
  servers: string
  security: LDAPSettings['security']
  accept_unencrypted: boolean
  ca_certificate: string
  bind_dn: string
  base_dn: string
  group_base_dn: string
  user_filter: string
  email_attribute: string
  name_attribute: string
  id_attribute: string
  default_role: string
}

const EMPTY: Form = {
  preset: 'ad', servers: '', security: 'ldaps', accept_unencrypted: false, ca_certificate: '', bind_dn: '',
  base_dn: '', group_base_dn: '', default_role: '', ...PRESETS.ad,
}

function toForm(config: LDAPConfig | null | undefined): Form {
  if (!config) return EMPTY
  return {
    preset: config.preset,
    servers: config.servers.join(', '),
    security: config.security,
    accept_unencrypted: config.security === 'none',
    ca_certificate: config.ca_certificate ?? '',
    bind_dn: config.bind_dn,
    base_dn: config.base_dn,
    group_base_dn: config.group_base_dn ?? '',
    user_filter: config.user_filter,
    email_attribute: config.email_attribute,
    name_attribute: config.name_attribute,
    id_attribute: config.id_attribute,
    default_role: config.default_role ?? '',
  }
}

const serverList = (form: Form) => form.servers.split(/[\s,]+/).filter(Boolean)

function toPayload(form: Form, mappings: RoleMapping[], password: string) {
  return {
    ...form,
    servers: serverList(form),
    ca_certificate: form.ca_certificate.trim() || null,
    group_base_dn: form.group_base_dn.trim() || null,
    default_role: form.default_role || null,
    role_mappings: mappingsToObject(mappings),
    bind_password: password || null,
  }
}

/** What a connection test covers: everything but the roles. */
const connectionKey = (form: Form, password: string) => JSON.stringify([{ ...form, default_role: '' }, password])

/** Where the service account's password goes. The saved one only works for the
 *  same target; the backend checks this too. */
const targetKey = (form: Form) =>
  JSON.stringify([serverList(form).sort(), form.security, form.ca_certificate.trim(), form.bind_dn.trim()])

const hintStyle: React.CSSProperties = { fontSize: 11, color: 'var(--text-muted)', marginTop: 3, lineHeight: 1.5 }
const columnsStyle: React.CSSProperties = {
  display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 12,
}

function Field({ id, label, help, children }: {
  id: string
  label: string
  help?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <div style={{ minWidth: 0 }}>
      <label htmlFor={id} className="field-label">{label}</label>
      {children}
      {help && <p style={hintStyle}>{help}</p>}
    </div>
  )
}

function SubCard({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div style={{ background: 'var(--bg-elevated)', border: '1px solid var(--border)', borderRadius: 10, overflow: 'hidden', marginBottom: 12 }}>
      <div style={{ padding: '10px 16px', borderBottom: '1px solid var(--border)', fontSize: 12, fontWeight: 600, color: 'var(--text-secondary)' }}>
        {title}
      </div>
      <div style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 14 }}>{children}</div>
    </div>
  )
}

/** The user a test looked up: their groups, ready to be mapped, and their role. */
function TestUser({ user, mappings, onMap }: {
  user: NonNullable<LDAPTestResult['user']>
  mappings: RoleMapping[]
  onMap: (dn: string) => void
}) {
  const mapped = new Set(mappings.map((m) => m.group.trim().toLowerCase()))
  return (
    <div style={{ fontSize: 12, color: 'var(--text-secondary)', overflowWrap: 'anywhere' }}>
      <p>
        <strong>{user.full_name}</strong>, {user.email || 'no email address, so this user can\'t sign in'}
      </p>
      <p style={{ marginTop: 4 }}>
        Role at the time of the test: <strong>{user.role?.replace('_', ' ') ?? 'no access'}</strong>
      </p>
      <p style={{ marginTop: 8 }}>{user.groups.length ? 'Groups:' : 'This user is in no group.'}</p>
      <ul style={{ listStyle: 'none', margin: '4px 0 0', padding: 0, maxHeight: 220, overflowY: 'auto' }}>
        {user.groups.map((dn) => (
          <li key={dn} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '3px 0' }}>
            <span style={{ flex: 1, fontFamily: 'var(--font-mono)', fontSize: 11 }}>{dn}</span>
            {mapped.has(dn.toLowerCase()) ? (
              <span style={{ color: 'var(--text-muted)' }}>mapped</span>
            ) : (
              <button type="button" className="btn btn-ghost btn-sm" aria-label={`Map ${dn}`} onClick={() => onMap(dn)}>
                Map
              </button>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}

/** LDAP / LDAPS sign-in (#166). */
export function LdapSection() {
  const addToast = useUIStore((s) => s.addToast)
  const { data: config, isLoading } = useLDAPConfig()
  const save = useUpdateLDAPConfig()
  const test = useTestLDAPConnection()

  const [expanded, setExpanded] = useState(false)
  const [enabled, setEnabled] = useState(false)
  const [form, setForm] = useState<Form>(EMPTY)
  const [password, setPassword] = useState('')
  const [mappings, setMappings] = useState<RoleMapping[]>([])
  const [testUser, setTestUser] = useState('')
  const [result, setResult] = useState<LDAPTestResult | null>(null)
  // The settings a connection test last passed for
  const [testedFor, setTestedFor] = useState<string | null>(null)

  useEffect(() => {
    if (!config) return // nothing saved: keep what was typed while loading
    setForm(toForm(config))
    setMappings(mappingsToRows(config.role_mappings))
    setEnabled(config.is_enabled)
  }, [config])

  const set = (change: Partial<Form>) => setForm((prev) => ({ ...prev, ...change }))
  const textProps = (key: keyof Form) => ({
    id: `ldap-${key}`,
    className: 'form-input',
    value: form[key] as string,
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => set({ [key]: e.target.value }),
    autoComplete: 'off',
    spellCheck: false,
  })

  const saved = toForm(config)
  const passwordNeeded = !password && (!config || targetKey(form) !== targetKey(saved))
  const complete = !!(form.servers.trim() && form.bind_dn.trim() && form.base_dn.trim())
    && !passwordNeeded
    && (form.security !== 'none' || form.accept_unencrypted)
  const testPassed = testedFor === connectionKey(form, password)
  const changed = enabled !== (config?.is_enabled ?? false)
    || !!password
    || JSON.stringify(form) !== JSON.stringify(saved)
    || !sameMappings(mappingsToObject(mappings), config?.role_mappings ?? {})

  function handlePreset(preset: Preset) {
    // Only replaces what was not adjusted by hand
    const change: Partial<Form> = { preset }
    for (const key of Object.keys(PRESETS.ad) as (keyof typeof PRESETS.ad)[]) {
      if (form[key] === PRESETS[form.preset][key]) change[key] = PRESETS[preset][key]
    }
    set(change)
  }

  function handleToggle(value: boolean) {
    setExpanded(true)
    if (value && !testPassed) {
      addToast('Run Test connection before enabling LDAP sign-in', 'error')
      return
    }
    setEnabled(value)
  }

  async function handleTest() {
    setResult(null)
    try {
      const res = await test.mutateAsync({ ...toPayload(form, mappings, password), test_username: testUser.trim() })
      setResult(res)
      // An unknown test user says nothing about the connection
      setTestedFor(res.ok || res.step === 'user' ? connectionKey(form, password) : null)
    } catch (err) {
      setTestedFor(null)
      addToast(getErrorMessage(err, 'Connection test failed'), 'error')
    }
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault()
    try {
      await save.mutateAsync({ ...toPayload(form, mappings, password), is_enabled: enabled })
      setPassword('') // never kept in the UI after a save
      setTestedFor(null)
      setResult(null)
      addToast('LDAP configuration saved', 'success')
    } catch (err) {
      addToast(getErrorMessage(err, 'Failed to save the LDAP configuration'), 'error')
    }
  }

  const statusText = isLoading
    ? 'Loading…'
    : config?.is_enabled
    ? 'LDAP sign-in active'
    : config
    ? 'Configured - inactive'
    : 'Not configured'

  return (
    <div style={{ marginTop: -16, marginBottom: 32 }} id="ldap-section">
      <div style={{
        background: 'var(--bg-surface)',
        border: `1px solid ${enabled ? 'var(--accent)' : 'var(--border)'}`,
        borderRadius: 12,
        overflow: 'hidden',
        transition: 'border-color 0.15s',
      }}>
        <div style={{ padding: '16px 20px', display: 'flex', alignItems: 'center', gap: 14 }}>
          <div style={{ width: 40, height: 40, borderRadius: 10, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--bg-elevated)', flexShrink: 0 }}>
            <FaBuildingUser size={16} aria-hidden="true" style={{ color: 'var(--text-secondary)' }} />
          </div>
          <div style={{ flex: 1 }}>
            <p style={{ fontSize: 14, fontWeight: 600, color: 'var(--text-primary)' }}>LDAP directory</p>
            <p style={{ fontSize: 11, color: 'var(--text-muted)' }}>Active Directory, OpenLDAP and similar - LDAPS / StartTLS</p>
          </div>
          <ToggleSwitch checked={enabled} onChange={handleToggle} ariaLabel="Toggle LDAP sign-in" />
        </div>

        <div style={{ padding: '0 20px 14px', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <span style={{ fontSize: 11, color: config?.is_enabled ? 'var(--green)' : 'var(--text-muted)' }}>{statusText}</span>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            style={{ fontSize: 11, padding: '2px 10px' }}
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? <>Collapse <FaChevronUp size={10} aria-hidden="true" /></> : <>Configure <FaChevronDown size={10} aria-hidden="true" /></>}
          </button>
        </div>

        {expanded && (
          <form onSubmit={handleSave}>
            <div style={{ borderTop: '1px solid var(--border)', padding: '20px 20px 0' }}>
              <SubCard title="Server">
                <div style={columnsStyle}>
                  <Field id="ldap-preset" label="Directory type">
                    <div className="select-wrap">
                      <select id="ldap-preset" className="form-input" value={form.preset} onChange={(e) => handlePreset(e.target.value as Preset)}>
                        <option value="ad">Active Directory</option>
                        <option value="openldap">OpenLDAP or other</option>
                      </select>
                    </div>
                  </Field>
                  <Field id="ldap-security" label="Encryption">
                    <div className="select-wrap">
                      <select
                        id="ldap-security"
                        className="form-input"
                        value={form.security}
                        onChange={(e) => set({ security: e.target.value as Form['security'], accept_unencrypted: false })}
                      >
                        <option value="ldaps">LDAPS (port 636)</option>
                        <option value="starttls">StartTLS (port 389)</option>
                        <option value="none">None (port 389)</option>
                      </select>
                    </div>
                  </Field>
                </div>
                {form.security === 'none' && (
                  <label style={{ display: 'flex', gap: 8, alignItems: 'flex-start', fontSize: 12, color: 'var(--text-secondary)' }}>
                    <input
                      type="checkbox"
                      checked={form.accept_unencrypted}
                      onChange={(e) => set({ accept_unencrypted: e.target.checked })}
                      style={{ marginTop: 2 }}
                    />
                    I understand that everyone&apos;s directory password crosses the network unencrypted
                  </label>
                )}
                <Field
                  id="ldap-servers"
                  label="Servers"
                  help="Full names, as in their certificates. Separate several with commas; the next one is used when the first is down. Add :port if it isn't the usual one."
                >
                  <input type="text" {...textProps('servers')} placeholder="dc1.example.com, dc2.example.com" />
                </Field>
                {form.security !== 'none' && (
                  <Field
                    id="ldap-ca_certificate"
                    label="CA certificate (optional)"
                    help="Needed when your own CA issued the servers' certificates. Paste it in PEM format."
                  >
                    <textarea
                      {...textProps('ca_certificate')}
                      rows={4}
                      placeholder="-----BEGIN CERTIFICATE-----"
                      style={{ fontFamily: 'var(--font-mono)', fontSize: 12, resize: 'vertical' }}
                    />
                  </Field>
                )}
                <div style={columnsStyle}>
                  <Field id="ldap-bind_dn" label="Service account" help="Read access is enough. IRDoc never changes the directory.">
                    <input
                      type="text"
                      {...textProps('bind_dn')}
                      placeholder={form.preset === 'ad' ? 'irdoc@example.com' : 'cn=irdoc,dc=example,dc=com'}
                    />
                  </Field>
                  <Field
                    id="ldap-password"
                    label="Service account password"
                    help={passwordNeeded && config
                      ? <strong>Enter it again: the servers, the encryption or the account changed.</strong>
                      : 'Stored encrypted.'}
                  >
                    <input
                      id="ldap-password"
                      type="password"
                      className="form-input"
                      placeholder={config && !passwordNeeded ? 'Leave empty to keep the saved one' : undefined}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      autoComplete="new-password"
                    />
                  </Field>
                </div>
                <Field id="ldap-base_dn" label="Base DN" help="Users and groups are searched below it.">
                  <input type="text" {...textProps('base_dn')} placeholder="dc=example,dc=com" />
                </Field>
                <details>
                  <summary style={{ fontSize: 12, color: 'var(--text-secondary)', cursor: 'pointer' }}>Search settings</summary>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 14, marginTop: 12 }}>
                    <Field
                      id="ldap-user_filter"
                      label="User filter"
                      help="{username} is replaced by what the user types. The filter must find exactly one user."
                    >
                      <input type="text" {...textProps('user_filter')} style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }} />
                    </Field>
                    <Field id="ldap-group_base_dn" label="Group base DN (optional)" help="If the groups are not below the base DN.">
                      <input type="text" {...textProps('group_base_dn')} />
                    </Field>
                    <div style={columnsStyle}>
                      <Field id="ldap-email_attribute" label="Email attribute">
                        <input type="text" {...textProps('email_attribute')} />
                      </Field>
                      <Field id="ldap-name_attribute" label="Name attribute">
                        <input type="text" {...textProps('name_attribute')} />
                      </Field>
                      <Field id="ldap-id_attribute" label="ID attribute" help="Must stay the same for a user, even after a rename.">
                        <input type="text" {...textProps('id_attribute')} />
                      </Field>
                    </div>
                  </div>
                </details>
              </SubCard>

              <SubCard title="Roles">
                <p style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                  Map groups to IRDoc roles by their full DN. Groups within groups count. If several match, the most
                  privileged role wins. Roles are updated at every sign-in.
                </p>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <RoleMappingsEditor rows={mappings} onChange={setMappings} placeholder="CN=SOC Analysts,OU=Groups,DC=example,DC=com" />
                </div>
                <Field id="ldap-default_role" label="Everyone else in the directory">
                  <div className="select-wrap" style={{ maxWidth: 260 }}>
                    <select
                      id="ldap-default_role"
                      className="form-input"
                      value={form.default_role}
                      onChange={(e) => set({ default_role: e.target.value })}
                    >
                      <option value="">No access</option>
                      <RoleOptions />
                    </select>
                  </div>
                </Field>
              </SubCard>

              <SubCard title="Test">
                <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', flexWrap: 'wrap' }}>
                  <div style={{ flex: '1 1 240px', maxWidth: 320 }}>
                    <label htmlFor="ldap-test-user" className="field-label">Username to look up (optional)</label>
                    <input
                      id="ldap-test-user"
                      type="text"
                      className="form-input"
                      value={testUser}
                      onChange={(e) => setTestUser(e.target.value)}
                      autoComplete="off"
                    />
                  </div>
                  <button type="button" className="btn btn-ghost" onClick={handleTest} disabled={!complete || test.isPending}>
                    {test.isPending ? 'Testing…' : 'Test connection'}
                  </button>
                </div>
                {!result && !enabled && (
                  <p style={{ ...hintStyle, marginTop: 0 }}>
                    LDAP sign-in can be enabled once the connection test passes. Look up a user to see their groups and map them.
                  </p>
                )}
                {result && (
                  <p
                    role="status"
                    style={{ fontSize: 12, color: !result.ok ? 'var(--red)' : testPassed ? 'var(--green)' : 'var(--text-muted)' }}
                  >
                    {!result.ok && <><FaXmark size={11} aria-hidden="true" /> {result.message}</>}
                    {result.ok && testPassed && <><FaCheck size={11} aria-hidden="true" /> {result.message}</>}
                    {result.ok && !testPassed && 'The settings changed since the last test - test again.'}
                  </p>
                )}
                {result?.user && (
                  <TestUser
                    user={result.user}
                    mappings={mappings}
                    onMap={(dn) => setMappings((prev) => [...prev, { group: dn, role: 'analyst' }])}
                  />
                )}
              </SubCard>
            </div>

            <div style={{ padding: '2px 20px 20px', display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setExpanded(false)}>Collapse</button>
              <button type="submit" className="btn btn-accent btn-sm" disabled={save.isPending || !changed || !complete}>
                {save.isPending ? 'Saving…' : 'Save LDAP configuration'}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  )
}
