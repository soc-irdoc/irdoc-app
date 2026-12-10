import { useEndMcpConnection } from '@/hooks/useMcp'
import type { McpConnection } from '@/hooks/useMcp'
import { formatRelative, getErrorMessage } from '@/lib/utils'
import { useUIStore } from '@/stores/uiStore'

interface Props {
  connections: McpConnection[]
  /** Everyone's connections, with their users */
  asAdmin: boolean
}

/** Assistants that can use IRDoc right now, each with a way to end it. */
export function McpConnections({ connections, asAdmin }: Props) {
  const addToast = useUIStore((s) => s.addToast)
  const end = useEndMcpConnection(asAdmin)

  async function handleEnd(connection: McpConnection) {
    try {
      await end.mutateAsync(connection.id)
      addToast(`${connection.assistant} can no longer use IRDoc${asAdmin ? ` as ${connection.user_name}` : ''}`, 'success')
    } catch (err) {
      addToast(getErrorMessage(err, 'Failed to end the connection'), 'error')
    }
  }

  return (
    <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
      {connections.map((c) => (
        <li key={c.id} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '8px 0' }}>
          <div style={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere' }}>
            <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }}>
              {asAdmin ? `${c.user_name} · ` : ''}{c.assistant}
              {c.client_name !== c.assistant && <span style={{ fontWeight: 400, color: 'var(--text-muted)' }}> ({c.client_name})</span>}
            </div>
            <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
              {c.can_write ? 'Can read and save AI texts' : 'Can read'} · last used {formatRelative(c.last_used_at)} · until{' '}
              {new Date(c.expires_at).toLocaleDateString()}
            </div>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm btn-ghost-danger"
            aria-label={`Disconnect ${c.assistant}${asAdmin ? ` for ${c.user_name}` : ''}`}
            onClick={() => handleEnd(c)}
            disabled={end.isPending}
          >
            Disconnect
          </button>
        </li>
      ))}
    </ul>
  )
}
