import { afterEach, describe, expect, it } from 'vitest'
import { disconnectSocket, getSocket } from '../websocket'
import { useAuthStore } from '@/stores/authStore'

describe('getSocket', () => {
  afterEach(() => disconnectSocket())

  it('hands the current access token to the Socket.IO handshake', () => {
    // Socket.IO only goes on once the callback is called
    const { auth } = getSocket() as unknown as { auth: (cb: (data: object) => void) => void }
    const sent: object[] = []
    for (const token of ['first', 'refreshed']) {
      useAuthStore.setState({ accessToken: token })
      auth((data) => sent.push(data))
    }
    expect(sent).toEqual([{ token: 'first' }, { token: 'refreshed' }])
  })
})
