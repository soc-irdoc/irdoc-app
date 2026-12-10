import { useState } from 'react'
import { Modal } from '@/components/common/Modal'
import { useChangeSignInMethod } from '@/hooks/useAdmin'
import { getErrorMessage } from '@/lib/utils'
import { useUIStore } from '@/stores/uiStore'
import type { OrgUser } from '@/types/admin'

type SignInMethod = OrgUser['auth_provider']

const LABELS: Record<SignInMethod, string> = {
  local: 'IRDoc password',
  oidc: 'Entra ID (SSO)',
  ldap: 'LDAP directory',
}

const HELP: Record<SignInMethod, string> = {
  local: 'They use the IRDoc password they had before. Accounts created by SSO or LDAP never had one, so those users could no longer sign in.',
  oidc: 'The next Entra ID user who signs in with this email is linked to the account, without its password. If TOTP is set up, the code is still needed once.',
  ldap: 'The account is linked now to the directory user with this email. Its role then comes from the LDAP group mappings.',
}

interface Props {
  user: OrgUser
  /** What the user can be switched to; not empty */
  methods: SignInMethod[]
  onClose: () => void
}

export function SignInMethodModal({ user, methods, onClose }: Props) {
  const addToast = useUIStore((s) => s.addToast)
  const change = useChangeSignInMethod()
  const [method, setMethod] = useState<SignInMethod>(methods[0])

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    try {
      await change.mutateAsync({ id: user.id, method })
      addToast(`Sign-in method of ${user.full_name} changed to ${LABELS[method]}`, 'success')
      onClose()
    } catch (err) {
      addToast(getErrorMessage(err, 'Failed to change the sign-in method'), 'error')
    }
  }

  return (
    <Modal open onClose={onClose} title={`How ${user.full_name} signs in`} size="sm">
      <form onSubmit={handleSubmit}>
        <label htmlFor="sign-in-method" className="field-label">New sign-in method</label>
        <div className="select-wrap">
          <select
            id="sign-in-method"
            className="form-input"
            value={method}
            onChange={(e) => setMethod(e.target.value as SignInMethod)}
          >
            {methods.map((m) => (
              <option key={m} value={m}>
                {LABELS[m]}{m === user.auth_provider ? ' (link again)' : ''}
              </option>
            ))}
          </select>
        </div>
        <p style={{ fontSize: 13, color: 'var(--text-secondary)', margin: '12px 0 20px' }}>
          {HELP[method]} {user.full_name} is signed out everywhere.
        </p>
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn btn-accent btn-sm" disabled={change.isPending}>
            {change.isPending ? 'Changing…' : 'Change'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
