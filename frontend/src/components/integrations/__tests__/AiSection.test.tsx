import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { AiConfig, AiPrompts } from '@/hooks/useAiConfig'

const addToast = vi.fn()
vi.mock('@/stores/uiStore', () => ({
  useUIStore: (sel: (s: { addToast: typeof addToast }) => unknown) => sel({ addToast }),
}))

let config: AiConfig
let prompts: AiPrompts
const save = vi.fn()
const test = vi.fn()
const savePrompt = vi.fn()
const resetPrompt = vi.fn()
vi.mock('@/hooks/useAiConfig', () => ({
  useAiConfig: () => ({ data: config }),
  useSaveAiConfig: () => ({ mutateAsync: save, isPending: false }),
  useTestAiConfig: () => ({ mutateAsync: test, isPending: false }),
  useAiPrompts: () => ({ data: prompts, isError: false }),
  useSaveAiPrompt: () => ({ mutateAsync: savePrompt, isPending: false }),
  useResetAiPrompt: () => ({ mutateAsync: resetPrompt, isPending: false }),
}))

import { AiSection } from '../AiSection'

const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const toggle = () => document.querySelector('.toggle-switch input') as HTMLInputElement
const button = (name: string) => screen.getByRole('button', { name })

beforeEach(() => {
  for (const mock of [addToast, save, test, savePrompt, resetPrompt]) mock.mockReset().mockResolvedValue({})
  config = {
    is_enabled: false, provider: 'ollama', model_name: 'llama3.2', endpoint_url: null, ollama_base_url: 'http://ollama:11434',
    debounce_seconds: 600, max_timeline_events: 20, has_api_key: false, environment_keys: [],
  }
  prompts = {
    rules: ['Use ONLY the evidence provided.'], max_length: 100,
    prompts: [
      { key: 'management', default: 'Built-in', customized: false, format: 'text', text: 'Built-in' },
      { key: 'legal', default: 'Built-in legal', customized: true, format: 'json', text: '{"tone": "formal"}' },
    ],
  }
})

describe('AI provider', () => {
  it('sets up Claude: key, test, save', async () => {
    test.mockResolvedValue({ success: true, error: null, available_models: ['claude-opus-5-5', 'claude-haiku-5-5'] })
    render(<AiSection />)
    fireEvent.click(toggle())
    expect(screen.getByText(/goes to your Ollama server only/)).toBeInTheDocument()

    type('Provider', 'anthropic')
    expect(screen.getByText(/Incident data is sent to Claude \(Anthropic\)/)).toBeInTheDocument()
    expect(screen.getByLabelText('Model')).toHaveValue('claude-opus-5-5')
    expect(button('Test connection')).toBeDisabled()
    fireEvent.click(button('Save AI configuration'))
    expect(addToast).toHaveBeenCalledWith('Enter the API key to enable AI', 'error')
    expect(save).not.toHaveBeenCalled()

    type('API key', 'sk-secret')
    fireEvent.click(button('Test connection'))
    expect(await screen.findByRole('status')).toHaveTextContent('claude-opus-5-5 is available')
    fireEvent.click(button('Save AI configuration'))
    await waitFor(() => expect(save).toHaveBeenCalledWith({
      is_enabled: true, provider: 'anthropic', model_name: 'claude-opus-5-5', api_key: 'sk-secret', endpoint_url: null,
      ollama_base_url: 'http://ollama:11434', debounce_seconds: 600, max_timeline_events: 20,
    }))
    await waitFor(() => expect(screen.getByLabelText('API key')).toHaveValue(''))
  })

  it('needs the Foundry key again for another endpoint', () => {
    Object.assign(config, { provider: 'foundry', model_name: 'dep', has_api_key: true, endpoint_url: 'https://a.openai.azure.com' })
    render(<AiSection />)
    fireEvent.click(screen.getByRole('button', { name: /Configure/ }))
    expect(button('Test connection')).toBeEnabled()
    type('Endpoint', 'https://b.openai.azure.com')
    expect(button('Test connection')).toBeDisabled()
  })

  it('shows why a test failed', async () => {
    test.mockResolvedValue({ success: false, error: 'OpenAI refused the API key.', available_models: [] })
    config.environment_keys = ['openai']
    render(<AiSection />)
    fireEvent.click(screen.getByRole('button', { name: /Configure/ }))
    type('Provider', 'openai')
    expect(screen.getByText(/A key is set on the server/)).toBeInTheDocument()
    fireEvent.click(button('Test connection'))
    expect(await screen.findByRole('status')).toHaveTextContent('OpenAI refused the API key.')
  })
})

describe('AI prompts (#212)', () => {
  it('saves own instructions and shows the fixed rules', async () => {
    render(<AiSection />)
    fireEvent.click(screen.getByRole('button', { name: /Management/ }))
    expect(screen.getByText('Use ONLY the evidence provided.')).toBeInTheDocument()
    expect(button('Save prompt')).toBeDisabled()
    expect(button('Reset to default')).toBeDisabled()
    type('Management instructions', 'Write in Romanian.')
    fireEvent.click(button('Save prompt'))
    await waitFor(() => expect(savePrompt).toHaveBeenCalledWith({ key: 'management', format: 'text', text: 'Write in Romanian.' }))
  })

  it('refuses broken JSON, too much text and no text', () => {
    render(<AiSection />)
    fireEvent.click(screen.getByRole('button', { name: /Legal/ }))
    for (const [text, problem] of [['{"tone": }', /Not valid JSON/], ['"x"', /object/], ['x'.repeat(101), /At most 100/], [' ', /Enter the instructions/]] as const) {
      type('Legal instructions', text)
      expect(screen.getByRole('alert')).toHaveTextContent(problem)
      expect(button('Save prompt')).toBeDisabled()
    }
    type('Legal instructions', '{"tone": "dry"}')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(button('Save prompt')).toBeEnabled()
  })

  it('resets a customized prompt', async () => {
    render(<AiSection />)
    expect(screen.getAllByText('Customized')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: /Legal/ }))
    fireEvent.click(button('Reset to default'))
    await waitFor(() => expect(resetPrompt).toHaveBeenCalledWith('legal'))
  })
})
