import { io, Socket } from 'socket.io-client'
import { useAuthStore } from '@/stores/authStore'
import { useUIStore } from '@/stores/uiStore'

let socket: Socket | null = null
/** Incidents this page shows. Rooms are lost with a connection, so every new one joins them again. */
const joined = new Set<string>()
let disconnectTimer: ReturnType<typeof setTimeout> | null = null

function clearDisconnectTimer() {
  if (disconnectTimer !== null) {
    clearTimeout(disconnectTimer)
    disconnectTimer = null
  }
}

export function getSocket(): Socket {
  if (!socket) {
    socket = io('/', {
      path: '/socket.io',
      // A function, so a reconnect uses the current token. Socket.IO waits for the
      // callback: returning the value instead never connects, without any error.
      auth: (cb) => cb({ token: useAuthStore.getState().accessToken }),
      reconnectionAttempts: 5,
      reconnectionDelay: 1000,
    })

    socket.on('connect', () => {
      clearDisconnectTimer()
      useUIStore.getState().setWsConnected(true)
      joined.forEach((id) => socket?.emit('join:incident', { incident_id: id }))
    })

    socket.on('disconnect', (reason) => {
      // The server closes connections whose access ended, e.g. after a password
      // change. Socket.IO doesn't retry by itself then; the server decides again.
      if (reason === 'io server disconnect' && useAuthStore.getState().accessToken) socket?.connect()
      // Only show the banner after 4 s - transient reconnects stay invisible
      disconnectTimer = setTimeout(() => {
        useUIStore.getState().setWsConnected(false)
      }, 4000)
    })

    socket.on('connect_error', () => {
      if (disconnectTimer === null) {
        disconnectTimer = setTimeout(() => {
          useUIStore.getState().setWsConnected(false)
        }, 4000)
      }
    })

    socket.on('reconnect', () => {
      clearDisconnectTimer()
      useUIStore.getState().setWsConnected(true)
    })

    socket.on('reconnect_failed', () => {
      clearDisconnectTimer()
      useUIStore.getState().setWsConnected(false)
    })

    socket.on('presence:update', ({ incident_id, users }: { incident_id: string; users: import('@/stores/uiStore').PresenceUser[] }) => {
      useUIStore.getState().setIncidentPresence(incident_id, users)
    })
  }
  return socket
}

// The connection may stay open as long as the access token is valid
useAuthStore.subscribe((state, previous) => {
  if (!socket || !state.accessToken || state.accessToken === previous.accessToken) return
  if (socket.connected) socket.emit('auth:refresh', { token: state.accessToken })
  else socket.connect()
})

export function joinIncident(incidentId: string) {
  joined.add(incidentId)
  const s = getSocket()
  if (s.connected) s.emit('join:incident', { incident_id: incidentId })
}

export function leaveIncident(incidentId: string) {
  joined.delete(incidentId)
  const s = getSocket()
  if (s.connected) s.emit('leave:incident', { incident_id: incidentId })
}

export function disconnectSocket() {
  clearDisconnectTimer()
  if (socket) {
    socket.disconnect()
    socket = null
  }
}
