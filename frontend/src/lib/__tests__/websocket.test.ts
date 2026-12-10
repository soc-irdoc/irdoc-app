import { beforeEach, describe, expect, it, vi } from 'vitest'

const { fake, handlers, io } = vi.hoisted(() => {
  const handlers: Record<string, (arg?: unknown) => void> = {}
  const fake = {
    connected: false,
    emit: vi.fn(),
    connect: vi.fn(),
    disconnect: vi.fn(),
    on: (event: string, handler: (arg?: unknown) => void) => { handlers[event] = handler },
  }
  return { fake, handlers, io: vi.fn<(...args: unknown[]) => typeof fake>(() => fake) }
})
vi.mock('socket.io-client', () => ({ io }))

import { disconnectSocket, getSocket, joinIncident, leaveIncident } from '../websocket'
import { useAuthStore } from '@/stores/authStore'

function connect() {
  fake.connected = true
  handlers.connect()
}

describe('live updates', () => {
  beforeEach(() => {
    disconnectSocket()
    fake.connected = false
    vi.clearAllMocks()
    useAuthStore.setState({ accessToken: 'first' })
    getSocket()
  })

  it('hands the current access token to the Socket.IO handshake', () => {
    // Socket.IO only goes on once the callback is called
    const { auth } = io.mock.calls[0][1] as { auth: (cb: (data: object) => void) => void }
    const sent: object[] = []
    auth((data) => sent.push(data))
    useAuthStore.setState({ accessToken: 'second' })
    auth((data) => sent.push(data))
    expect(sent).toEqual([{ token: 'first' }, { token: 'second' }])
  })

  it('joins the open incident again after every reconnect', () => {
    joinIncident('a')
    leaveIncident('a')
    joinIncident('b')
    expect(fake.emit).not.toHaveBeenCalled()
    connect()
    connect()
    expect(fake.emit.mock.calls).toEqual([
      ['join:incident', { incident_id: 'b' }], ['join:incident', { incident_id: 'b' }],
    ])
    leaveIncident('b')
  })

  it('tells the server about a new token, or connects again with it', () => {
    connect()
    useAuthStore.setState({ accessToken: 'second' })
    expect(fake.emit).toHaveBeenCalledWith('auth:refresh', { token: 'second' })
    fake.connected = false
    useAuthStore.setState({ accessToken: 'third' })
    expect(fake.connect).toHaveBeenCalledTimes(1)
  })

  it('tries once more when the server closed the connection, unless signed out', () => {
    connect()
    handlers.disconnect('io server disconnect')
    expect(fake.connect).toHaveBeenCalledTimes(1)
    useAuthStore.setState({ accessToken: null })
    handlers.disconnect('io server disconnect')
    expect(fake.connect).toHaveBeenCalledTimes(1)
  })
})
