import { useEffect, useState } from 'react'
import { FaCheck, FaChevronDown, FaChevronUp, FaRobot, FaXmark } from 'react-icons/fa6'
import { ToggleSwitch } from '@/components/common/ToggleSwitch'
import { useAiConfig, useSaveAiConfig, useTestAiConfig } from '@/hooks/useAiConfig'
import type { AiConfig, AiProvider, AiTestResult } from '@/hooks/useAiConfig'
import { getErrorMessage } from '@/lib/utils'
import { useUIStore } from '@/stores/uiStore'
import { AiPrompts } from './AiPrompts'
import { Field, SubCard } from './SettingsCard'
import { columnsStyle, hintStyle } from './settingsCardStyles'

const PROVIDERS: Record<AiProvider, { label: string; model: string; modelLabel: string; modelHelp: string }> = {
  anthropic: {
    label: 'Claude (Anthropic)',
    model: 'claude-opus-5-5',
    modelLabel: 'Model',
    modelHelp: 'Test the connection to choose from your models.',
  },
  openai: {
    label: 'OpenAI',
    model: '',
    modelLabel: 'Model',
    modelHelp: 'Test the connection to choose from your models.',
  },
  foundry: {
    label: 'Microsoft Foundry',
    model: '',
    modelLabel: 'Deployment name',
    modelHelp: 'The name you gave the deployment in Foundry. Claude deployments are not supported here.',
  },
  ollama: {
    label: 'Ollama (local)',
    model: 'llama3.2',
    modelLabel: 'Model',
    modelHelp: 'A model you have pulled. Test the connection to see them.',
  },
}

interface Form {
  isEnabled: boolean
  provider: AiProvider
  model: string
  endpointUrl: string
  ollamaBaseUrl: string
  debounceSeconds: string
  maxTimelineEvents: string
}

function toForm(config: AiConfig): Form {
  return {
    isEnabled: config.is_enabled,
    provider: config.provider,
    model: config.model_name,
    endpointUrl: config.endpoint_url ?? '',
    ollamaBaseUrl: config.ollama_base_url,
    debounceSeconds: String(config.debounce_seconds),
    maxTimelineEvents: String(config.max_timeline_events),
  }
}

/** What leaves IRDoc, and where it goes. */
function DataNotice({ provider }: { provider: AiProvider }) {
  return (
    <div style={{ background: 'var(--bg-elevated)', border: '1px solid var(--border)', borderRadius: 8, padding: '10px 14px', fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.6 }}>
      {provider === 'ollama' ? (
        <><strong style={{ color: 'var(--text-primary)' }}>Incident data goes to your Ollama server only.</strong>{' '}</>
      ) : (
        <><strong style={{ color: 'var(--text-primary)' }}>Incident data is sent to {PROVIDERS[provider].label}</strong> under your company&apos;s contract.{' '}</>
      )}
      For each text, IRDoc sends the incident&apos;s title and key facts, the timeline (the first 200 characters of each
      entry) and the previous version of the report. IOC descriptions send the IOC and its enrichment results.
      Evidence files are never sent.
    </div>
  )
}

export function AiSection() {
  const { data: config } = useAiConfig()
  return (
    <div style={{ marginBottom: 32 }} id="ai-section">
      <h3 style={{ fontSize: 14, fontWeight: 600, color: 'var(--text-primary)', marginBottom: 12 }}>
        AI
      </h3>
      <p style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 14, marginTop: -8 }}>
        Summaries, recommendations and report texts, written by the AI provider you choose.
      </p>
      {config ? <ProviderCard config={config} /> : <p style={{ fontSize: 12, color: 'var(--text-muted)' }}>Loading…</p>}
      <AiPrompts />
    </div>
  )
}

function ProviderCard({ config }: { config: AiConfig }) {
  const addToast = useUIStore((s) => s.addToast)
  const save = useSaveAiConfig()
  const test = useTestAiConfig()

  const [expanded, setExpanded] = useState(false)
  const [form, setForm] = useState<Form>(() => toForm(config))
  const [apiKey, setApiKey] = useState('')
  const [result, setResult] = useState<AiTestResult | null>(null)
  const [models, setModels] = useState<string[]>([])

  useEffect(() => setForm(toForm(config)), [config])

  const set = (change: Partial<Form>) => {
    setForm((prev) => ({ ...prev, ...change }))
    setResult(null)
  }

  const provider = PROVIDERS[form.provider]
  const isCloud = form.provider !== 'ollama'
  // The saved key only works for the provider and endpoint it was entered for
  const savedKeyFits = config.has_api_key && config.provider === form.provider
    && (form.provider !== 'foundry' || (config.endpoint_url ?? '') === form.endpointUrl.trim())
  const keyOnServer = config.environment_keys.includes(form.provider)
  const hasAccess = !isCloud || !!apiKey.trim() || savedKeyFits || keyOnServer
  const hasAddress = form.provider === 'foundry' ? !!form.endpointUrl.trim() : isCloud || !!form.ollamaBaseUrl.trim()
  const canTest = hasAccess && hasAddress && (form.provider !== 'foundry' || !!form.model.trim())
  const missing = !hasAddress ? 'address' : !hasAccess ? 'API key' : !form.model.trim() ? provider.modelLabel.toLowerCase() : null

  const connection = {
    provider: form.provider,
    model_name: form.model.trim(),
    api_key: isCloud ? apiKey.trim() || null : null,
    endpoint_url: form.provider === 'foundry' ? form.endpointUrl.trim() : null,
    ollama_base_url: form.ollamaBaseUrl.trim(),
  }

  function handleProvider(next: AiProvider) {
    setApiKey('')
    setModels([])
    set({ provider: next, model: next === config.provider ? config.model_name : PROVIDERS[next].model })
  }

  async function handleTest() {
    setResult(null)
    try {
      const res = await test.mutateAsync(connection)
      setResult(res)
      setModels(res.available_models)
    } catch (err) {
      setResult({ success: false, error: getErrorMessage(err, 'The connection test failed'), available_models: [] })
    }
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault()
    if (form.isEnabled && missing) {
      addToast(`Enter the ${missing} to enable AI`, 'error')
      return
    }
    try {
      await save.mutateAsync({
        ...connection,
        is_enabled: form.isEnabled,
        debounce_seconds: Number(form.debounceSeconds),
        max_timeline_events: Number(form.maxTimelineEvents),
      })
      setApiKey('') // never kept in the UI after a save
      addToast('AI configuration saved', 'success')
    } catch (err) {
      addToast(getErrorMessage(err, 'Failed to save the AI configuration'), 'error')
    }
  }

  return (
    <div style={{
      background: 'var(--bg-surface)',
      border: `1px solid ${form.isEnabled ? 'var(--accent)' : 'var(--border)'}`,
      borderRadius: 12,
      overflow: 'hidden',
      transition: 'border-color 0.15s',
    }}>
      <div style={{ padding: '16px 20px', display: 'flex', alignItems: 'center', gap: 14 }}>
        <div style={{ width: 40, height: 40, borderRadius: 10, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--bg-elevated)', flexShrink: 0 }}>
          <FaRobot size={16} aria-hidden="true" style={{ color: 'var(--text-secondary)' }} />
        </div>
        <div style={{ flex: 1 }}>
          <p style={{ fontSize: 14, fontWeight: 600, color: 'var(--text-primary)' }}>AI provider</p>
          <p style={{ fontSize: 11, color: 'var(--text-muted)' }}>Claude, OpenAI, Microsoft Foundry, or Ollama in your own network</p>
        </div>
        <ToggleSwitch
          checked={form.isEnabled}
          onChange={(v) => { setForm((prev) => ({ ...prev, isEnabled: v })); setExpanded(true) }}
          ariaLabel="Enable AI"
        />
      </div>

      <div style={{ padding: '0 20px 14px', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <span style={{ fontSize: 11, color: config.is_enabled ? 'var(--green)' : 'var(--text-muted)' }}>
          {config.is_enabled ? `Enabled - ${PROVIDERS[config.provider].label}, ${config.model_name}` : 'Disabled'}
        </span>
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
            <SubCard title="Provider">
              <div style={columnsStyle}>
                <Field id="ai-provider" label="Provider">
                  <div className="select-wrap">
                    <select id="ai-provider" className="form-input" value={form.provider} onChange={(e) => handleProvider(e.target.value as AiProvider)}>
                      {(Object.keys(PROVIDERS) as AiProvider[]).map((p) => <option key={p} value={p}>{PROVIDERS[p].label}</option>)}
                    </select>
                  </div>
                </Field>
                <Field id="ai-model" label={provider.modelLabel} help={models.length ? `${models.length} available. Click the field to choose, or type a name.` : provider.modelHelp}>
                  <input
                    id="ai-model"
                    type="text"
                    className="form-input"
                    list="ai-models"
                    value={form.model}
                    onChange={(e) => set({ model: e.target.value })}
                    autoComplete="off"
                    spellCheck={false}
                  />
                  <datalist id="ai-models">{models.map((m) => <option key={m} value={m} />)}</datalist>
                </Field>
              </div>

              {form.provider === 'foundry' && (
                <Field id="ai-endpoint" label="Endpoint" help="From the Foundry portal. The path after the host name doesn't matter.">
                  <input
                    id="ai-endpoint"
                    type="text"
                    className="form-input"
                    placeholder="https://my-resource.openai.azure.com"
                    value={form.endpointUrl}
                    onChange={(e) => set({ endpointUrl: e.target.value })}
                    autoComplete="off"
                    spellCheck={false}
                  />
                </Field>
              )}

              {isCloud ? (
                <Field
                  id="ai-key"
                  label="API key"
                  help={savedKeyFits
                    ? 'Stored encrypted.'
                    : keyOnServer
                    ? 'A key is set on the server and is used if you leave this empty.'
                    : 'From your company\'s account with the provider. A chat subscription is not enough. Stored encrypted.'}
                >
                  <input
                    id="ai-key"
                    type="password"
                    className="form-input"
                    placeholder={savedKeyFits ? 'Leave empty to keep the saved key' : undefined}
                    value={apiKey}
                    onChange={(e) => { setApiKey(e.target.value); setResult(null) }}
                    autoComplete="new-password"
                  />
                </Field>
              ) : (
                <Field
                  id="ai-ollama-url"
                  label="Ollama address"
                  help="http://ollama:11434 is the bundled Ollama (docker compose --profile ai). Use http://host.docker.internal:11434 for one installed on a Mac or Windows host."
                >
                  <input
                    id="ai-ollama-url"
                    type="text"
                    className="form-input"
                    value={form.ollamaBaseUrl}
                    onChange={(e) => set({ ollamaBaseUrl: e.target.value })}
                    autoComplete="off"
                    spellCheck={false}
                  />
                </Field>
              )}

              <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <button type="button" className="btn btn-ghost btn-sm" onClick={handleTest} disabled={!canTest || test.isPending}>
                  {test.isPending ? 'Testing…' : 'Test connection'}
                </button>
                {result && (
                  <span role="status" style={{ flex: 1, minWidth: 200, fontSize: 12, overflowWrap: 'anywhere', color: result.success ? 'var(--green)' : 'var(--red)' }}>
                    {result.success
                      ? <><FaCheck size={11} aria-hidden="true" /> {form.model.trim() ? `Connected, ${form.model.trim()} is available` : 'Connected. Now choose a model.'}</>
                      : <><FaXmark size={11} aria-hidden="true" /> {result.error}</>}
                  </span>
                )}
                {!result && <span style={{ ...hintStyle, marginTop: 0 }}>No incident data is sent for the test.</span>}
              </div>

              <DataNotice provider={form.provider} />
            </SubCard>

            <SubCard title="Report generation">
              <div style={columnsStyle}>
                <Field id="ai-debounce" label="Wait before regenerating (seconds)" help="AI reports are updated this long after the last change to the incident. 10 to 3600.">
                  <input
                    id="ai-debounce" type="number" className="form-input" min={10} max={3600} required
                    value={form.debounceSeconds} onChange={(e) => setForm((prev) => ({ ...prev, debounceSeconds: e.target.value }))}
                  />
                </Field>
                <Field id="ai-events" label="Max timeline events" help="How many timeline entries the AI gets. Lower it for small local models. 1 to 200.">
                  <input
                    id="ai-events" type="number" className="form-input" min={1} max={200} required
                    value={form.maxTimelineEvents} onChange={(e) => setForm((prev) => ({ ...prev, maxTimelineEvents: e.target.value }))}
                  />
                </Field>
              </div>
              <p style={{ ...hintStyle, marginTop: 0 }}>
                Every generation creates a new version of the report. Earlier versions are kept.
              </p>
            </SubCard>
          </div>

          <div style={{ padding: '2px 20px 20px', display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setExpanded(false)}>Collapse</button>
            <button type="submit" className="btn btn-accent btn-sm" disabled={save.isPending}>
              {save.isPending ? 'Saving…' : 'Save AI configuration'}
            </button>
          </div>
        </form>
      )}
    </div>
  )
}
