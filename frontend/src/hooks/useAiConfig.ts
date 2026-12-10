import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import apiClient from '@/lib/apiClient'
import type { ApiResponse } from '@/types/api'

export type AiProvider = 'anthropic' | 'openai' | 'foundry' | 'ollama'

interface AiSettings {
  is_enabled: boolean
  provider: AiProvider
  model_name: string
  /** Microsoft Foundry only */
  endpoint_url: string | null
  ollama_base_url: string
  debounce_seconds: number
  max_timeline_events: number
}

export interface AiConfig extends AiSettings {
  /** The key itself is never returned by the API */
  has_api_key: boolean
  /** Providers with a key set on the server */
  environment_keys: AiProvider[]
}

export interface AiConfigPayload extends AiSettings {
  /** null keeps the saved key, for the same provider and endpoint */
  api_key: string | null
}

export type AiTestPayload = Pick<
  AiConfigPayload, 'provider' | 'model_name' | 'api_key' | 'endpoint_url' | 'ollama_base_url'
>

export interface AiTestResult {
  success: boolean
  error: string | null
  available_models: string[]
}

export type AiPromptKey = 'management' | 'analyst' | 'legal' | 'recommendations'
export type AiPromptFormat = 'text' | 'json'

export interface AiPrompt {
  key: AiPromptKey
  default: string
  customized: boolean
  format: AiPromptFormat
  text: string
}

export interface AiPrompts {
  prompts: AiPrompt[]
  /** Always added by IRDoc */
  rules: string[]
  max_length: number
}

export function useAiConfig() {
  return useQuery({
    queryKey: ['ai-config'],
    queryFn: async () => {
      const res = await apiClient.get<ApiResponse<AiConfig>>('/admin/ai')
      return res.data.data
    },
  })
}

export const AI_DISABLED_HINT = 'AI is disabled. Enable it in Integrations → AI.'

/**
 * Whether AI is enabled for the org. Readable by every role.
 * `disabled` is true only once the server has confirmed AI is off, so AI
 * controls don't flash greyed-out while the status loads.
 */
export function useAiStatus() {
  const query = useQuery({
    queryKey: ['ai-status'],
    queryFn: async () => {
      const res = await apiClient.get<ApiResponse<{ enabled: boolean }>>('/ai/status')
      return res.data.data
    },
    staleTime: 60 * 1000,
  })
  return { enabled: query.data?.enabled ?? false, disabled: query.data?.enabled === false }
}

export function useSaveAiConfig() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (payload: AiConfigPayload) => {
      const res = await apiClient.put<ApiResponse<AiConfig>>('/admin/ai', payload)
      return res.data.data
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['ai-config'] })
      qc.invalidateQueries({ queryKey: ['ai-status'] })
    },
  })
}

/** Lists the models; with a model name, also lets it answer once. */
export function useTestAiConfig() {
  return useMutation({
    mutationFn: async (payload: AiTestPayload) => {
      const res = await apiClient.post<ApiResponse<AiTestResult>>('/admin/ai/test', payload)
      return res.data.data
    },
  })
}

// ── Prompts (#212) ─────────────────────────────────────────

export function useAiPrompts() {
  return useQuery({
    queryKey: ['ai-prompts'],
    queryFn: async () => {
      const res = await apiClient.get<ApiResponse<AiPrompts>>('/admin/ai/prompts')
      return res.data.data
    },
  })
}

export function useSaveAiPrompt() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ key, ...body }: { key: AiPromptKey; format: AiPromptFormat; text: string }) => {
      const res = await apiClient.put<ApiResponse<AiPrompts>>(`/admin/ai/prompts/${key}`, body)
      return res.data.data
    },
    onSuccess: (data) => qc.setQueryData(['ai-prompts'], data),
  })
}

export function useResetAiPrompt() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (key: AiPromptKey) => {
      const res = await apiClient.delete<ApiResponse<AiPrompts>>(`/admin/ai/prompts/${key}`)
      return res.data.data
    },
    onSuccess: (data) => qc.setQueryData(['ai-prompts'], data),
  })
}
