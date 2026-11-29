import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type InternalAxiosRequestConfig } from 'axios'
import apiClient from '@/lib/apiClient'
import { useAuthStore } from '@/stores/authStore'

// A 401 from the sign-in form means wrong credentials, not an expired
// session: the page must get the error to show it, without a reload to
// /login wiping the message.

function respond401(detail: string) {
  apiClient.defaults.adapter = (config: InternalAxiosRequestConfig) =>
    Promise.reject(
      new AxiosError('Unauthorized', 'ERR_BAD_REQUEST', config, null, {
        status: 401,
        statusText: 'Unauthorized',
        data: { detail },
        headers: {},
        config,
      }),
    )
}

describe('apiClient 401 handling on auth endpoints', () => {
  const originalAdapter = apiClient.defaults.adapter
  let clearAuth: ReturnType<typeof vi.spyOn>

  beforeEach(() => {
    clearAuth = vi.spyOn(useAuthStore.getState(), 'clearAuth')
  })

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter
    clearAuth.mockRestore()
  })

  it('hands a failed sign-in back to the caller without signing out or reloading', async () => {
    respond401('Invalid credentials')

    const err = await apiClient.post('/auth/login', { email: 'a@b.c', password: 'x' }).catch((e) => e)

    expect(err.response.status).toBe(401)
    expect(err.response.data.detail).toBe('Invalid credentials')
    expect(clearAuth).not.toHaveBeenCalled()
  })

  it('still treats a 401 on other auth endpoints as a lost session', async () => {
    respond401('Not authenticated')

    await apiClient.get('/auth/me').catch(() => undefined)

    expect(clearAuth).toHaveBeenCalled()
  })
})
