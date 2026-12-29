import { keepPreviousData, useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import apiClient from '@/lib/apiClient'
import type { Incident, CreateIncidentPayload, UpdateIncidentPayload, IncidentStats, IncidentSource } from '@/types/incident'
import type { ApiResponse } from '@/types/api'

export function useIncidents(params?: {
  status?: string
  search?: string
  source?: string
  page?: number
  per_page?: number
  sort?: string
  order?: 'asc' | 'desc'
}) {
  return useQuery({
    queryKey: ['incidents', params],
    queryFn: async () => {
      const res = await apiClient.get<ApiResponse<Incident[]>>('/incidents', { params })
      return res.data
    },
    // Keep showing the current page while the next one loads (#127).
    placeholderData: keepPreviousData,
  })
}

export function useIncident(id: string) {
  return useQuery({
    queryKey: ['incident', id],
    queryFn: async () => {
      const res = await apiClient.get<ApiResponse<Incident>>(`/incidents/${id}`)
      return res.data.data
    },
    enabled: !!id,
  })
}

export function useIncidentStats(id: string) {
  return useQuery({
    queryKey: ['incident-stats', id],
    queryFn: async () => {
      const res = await apiClient.get<ApiResponse<IncidentStats>>(`/incidents/${id}/stats`)
      return res.data.data
    },
    enabled: !!id,
  })
}

export function useCreateIncident() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (payload: CreateIncidentPayload) => {
      const res = await apiClient.post<ApiResponse<Incident>>('/incidents', payload)
      return res.data.data
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['incidents'] })
    },
  })
}

export function useUpdateIncident(id: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (payload: UpdateIncidentPayload) => {
      const res = await apiClient.put<ApiResponse<Incident>>(`/incidents/${id}`, payload)
      return res.data.data
    },
    // A reload that started earlier must not land after this save with older data
    onMutate: () => qc.cancelQueries({ queryKey: ['incident', id] }),
    onSuccess: (data) => {
      qc.setQueryData(['incident', id], data)
      qc.invalidateQueries({ queryKey: ['incidents'] })
    },
  })
}

export interface BulkSourceResult {
  updated: number
  skipped: number
  not_found: number
}

// Set Source on many incidents at once (#153)
export function useBulkSetSource() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (payload: { ids: string[]; source: IncidentSource; overwrite: boolean }) => {
      const res = await apiClient.post<ApiResponse<BulkSourceResult>>('/incidents/bulk/source', payload)
      return res.data.data
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['incidents'] })
      qc.invalidateQueries({ queryKey: ['incident'] })
    },
  })
}

export function useIncidentTemplates() {
  return useQuery({
    queryKey: ['incident-templates'],
    queryFn: async () => {
      const res = await apiClient.get<ApiResponse<Array<{ id: string; name: string; slug: string; is_hidden: boolean }>>>('/templates/incident')
      return res.data.data
    },
  })
}

export function useToggleHideIncidentTemplate() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ templateId, hidden }: { templateId: string; hidden: boolean }) => {
      const res = await apiClient.put(`/templates/incident/${templateId}`, { is_hidden: hidden })
      return res.data.data
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['incident-templates'] })
      qc.invalidateQueries({ queryKey: ['incident-templates-admin'] })
    },
  })
}

export function useDeleteIncident() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: string) => {
      await apiClient.delete(`/incidents/${id}`)
    },
    onSuccess: (_, id) => {
      qc.invalidateQueries({ queryKey: ['incident', id] })
      qc.invalidateQueries({ queryKey: ['incidents'] })
    },
  })
}
