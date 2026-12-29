import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import apiClient from '@/lib/apiClient'
import type { ApiResponse } from '@/types/api'

/** AI assistants connected through MCP (#209). */

export type McpVendor = 'claude' | 'chatgpt' | 'copilot' | 'local'

export interface McpConnection {
  id: string
  assistant: string
  client_name: string
  user_name: string
  user_email: string
  can_write: boolean
  created_at: string
  last_used_at: string
  expires_at: string
}

export interface McpManualClient {
  client_id: string
  name: string
  vendor: McpVendor
  redirect_uri: string
  created_at: string
}

export interface McpSettings {
  enabled: boolean
  vendors: McpVendor[]
  /** Days until the user has to approve a connection again, 1 to 90 */
  connection_days: number
  /** Off: assistants may only read */
  allow_write: boolean
  unavailable_reason: string | null
  server_url: string
  authorization_url: string
  token_url: string
  scopes: string
  clients: McpManualClient[]
  connections: McpConnection[]
}

export interface ApprovalDetails {
  vendor: McpVendor
  assistant: string
  /** Chosen by the app itself, so not proof of anything */
  client_name: string
  host: string
  can_write: boolean
  days: number
}

const ADMIN_KEY = ['mcp-settings']
const OWN_KEY = ['mcp-connections']

export function useMcpSettings() {
  return useQuery({
    queryKey: ADMIN_KEY,
    queryFn: async () => (await apiClient.get<ApiResponse<McpSettings>>('/admin/mcp')).data.data,
  })
}

export function useSaveMcpSettings() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (payload: { enabled: boolean; vendors: McpVendor[]; connection_days: number; allow_write: boolean }) =>
      (await apiClient.put<ApiResponse<McpSettings>>('/admin/mcp', payload)).data.data,
    onSuccess: (data) => qc.setQueryData(ADMIN_KEY, data),
  })
}

export function useCreateMcpClient() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (payload: { vendor: McpVendor; name: string; redirect_uri: string }) =>
      (await apiClient.post<ApiResponse<{ client_id: string; client_secret: string }>>('/admin/mcp/clients', payload)).data.data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ADMIN_KEY }),
  })
}

export function useDeleteMcpClient() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (clientId: string) => { await apiClient.delete(`/admin/mcp/clients/${clientId}`) },
    onSuccess: () => qc.invalidateQueries({ queryKey: ADMIN_KEY }),
  })
}

export function useMyMcpConnections() {
  return useQuery({
    queryKey: OWN_KEY,
    queryFn: async () => (await apiClient.get<ApiResponse<McpConnection[]>>('/mcp/connections')).data.data,
  })
}

/** asAdmin: anyone's connection, else only one's own. */
export function useEndMcpConnection(asAdmin: boolean) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => { await apiClient.delete(`${asAdmin ? '/admin' : ''}/mcp/connections/${id}`) },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ADMIN_KEY })
      qc.invalidateQueries({ queryKey: OWN_KEY })
    },
  })
}

export function useApprovalDetails(request: string | null) {
  return useQuery({
    queryKey: ['mcp-approval', request],
    enabled: !!request,
    retry: false,
    queryFn: async () =>
      (await apiClient.post<ApiResponse<ApprovalDetails>>('/mcp/authorize/details', { request })).data.data,
  })
}

export function useDecideApproval() {
  return useMutation({
    mutationFn: async (payload: { request: string; approve: boolean; allow_write: boolean }) =>
      (await apiClient.post<ApiResponse<{ redirect_to: string }>>('/mcp/authorize', payload)).data.data,
  })
}
