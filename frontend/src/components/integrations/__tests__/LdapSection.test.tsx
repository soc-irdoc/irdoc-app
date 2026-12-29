import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { LDAPConfig } from '@/types/admin'

const addToast = vi.fn()
vi.mock('@/stores/uiStore', () => ({
  useUIStore: (sel: (s: { addToast: typeof addToast }) => unknown) => sel({ addToast }),
}))

let config: LDAPConfig | null = null
const save = vi.fn()
const test = vi.fn()
vi.mock('@/hooks/useAdmin', () => ({
  useLDAPConfig: () => ({ data: config, isLoading: false }),
  useUpdateLDAPConfig: () => ({ mutateAsync: save, isPending: false }),
  useTestLDAPConnection: () => ({ mutateAsync: test, isPending: false }),
}))

import { LdapSection } from '../LdapSection'

const GROUP = 'CN=SOC Analysts,DC=corp,DC=test'
const SAVED: LDAPConfig = {
  id: 'l1', is_enabled: false, preset: 'openldap', servers: ['ldap.corp.test'], security: 'ldaps', ca_certificate: null,
  bind_dn: 'cn=svc,dc=corp,dc=test', base_dn: 'dc=corp,dc=test', group_base_dn: null, user_filter: '(uid={username})',
  email_attribute: 'mail', name_attribute: 'cn', id_attribute: 'entryUUID', role_mappings: {}, default_role: null,
}

function renderSection() {
  const view = render(<LdapSection />)
  fireEvent.click(screen.getByRole('button', { name: /Configure/ }))
  return view
}

const field = (label: string | RegExp) => screen.getByLabelText(label) as HTMLInputElement
const type = (label: string | RegExp, value: string) => fireEvent.change(field(label), { target: { value } })
const toggle = () => document.querySelector('.toggle-switch input') as HTMLInputElement
const saveBtn = () => screen.getByRole('button', { name: 'Save LDAP configuration' })
const testBtn = () => screen.getByRole('button', { name: 'Test connection' })

describe('LdapSection', () => {
  beforeEach(() => {
    addToast.mockReset()
    save.mockReset().mockResolvedValue({})
    test.mockReset().mockResolvedValue({ ok: true, step: 'done', message: 'The connection works.', user: null })
    config = null
  })

  it('sets up a new directory: test, map a group the test found, enable, save', async () => {
    test.mockResolvedValue({
      ok: true, step: 'done', message: 'The connection works and the user was found.',
      user: { dn: 'CN=Ada', email: 'ada@corp.test', full_name: 'Ada', groups: [GROUP], role: null },
    })
    renderSection()
    expect(testBtn()).toBeDisabled()
    type('Servers', 'dc1.corp.test, dc2.corp.test:3269')
    type('Service account', 'svc@corp.test')
    type('Base DN', 'dc=corp,dc=test')
    expect(testBtn()).toBeDisabled()
    type('Service account password', 's3cret')

    fireEvent.click(toggle())
    expect(toggle().checked).toBe(false)
    expect(addToast).toHaveBeenCalledWith(expect.stringMatching(/Test connection/), 'error')

    type(/Username to look up/, 'ada')
    fireEvent.click(testBtn())
    expect(await screen.findByText('no access')).toBeInTheDocument()
    expect(test.mock.calls[0][0]).toMatchObject({ servers: ['dc1.corp.test', 'dc2.corp.test:3269'], test_username: 'ada' })

    fireEvent.click(screen.getByRole('button', { name: `Map ${GROUP}` }))
    fireEvent.click(toggle()) // a new mapping doesn't need a new test
    expect(toggle().checked).toBe(true)
    fireEvent.click(saveBtn())
    await waitFor(() => expect(save).toHaveBeenCalled())
    expect(save.mock.calls[0][0]).toMatchObject({
      preset: 'ad', security: 'ldaps', bind_password: 's3cret', role_mappings: { [GROUP]: 'analyst' },
      default_role: null, is_enabled: true, id_attribute: 'objectGUID',
    })
    await waitFor(() => expect(field('Service account password').value).toBe(''))
  })

  it('asks for the password again only when the server or account changes', () => {
    config = SAVED
    renderSection()
    expect(saveBtn()).toBeDisabled() // nothing changed yet
    fireEvent.change(screen.getByLabelText('Everyone else in the directory'), { target: { value: 'viewer' } })
    expect(saveBtn()).toBeEnabled()

    type('Servers', 'other.corp.test')
    expect(saveBtn()).toBeDisabled()
    expect(testBtn()).toBeDisabled()
    expect(screen.getByText(/Enter it again/)).toBeInTheDocument()
    type('Service account password', 's3cret')
    expect(saveBtn()).toBeEnabled()
  })

  it('needs a confirmation for an unencrypted connection', () => {
    config = SAVED
    renderSection()
    type('Service account password', 's3cret')
    fireEvent.change(screen.getByLabelText('Encryption'), { target: { value: 'none' } })
    expect(saveBtn()).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox', { name: /crosses the network unencrypted/ }))
    expect(saveBtn()).toBeEnabled()
  })

  it('a failed test shows why and keeps sign-in off', async () => {
    config = SAVED
    test.mockResolvedValue({ ok: false, step: 'certificate', message: 'The certificate of ldap.corp.test is not trusted.', user: null })
    renderSection()
    fireEvent.click(testBtn())
    expect(await screen.findByRole('status')).toHaveTextContent('not trusted')
    fireEvent.click(toggle())
    expect(toggle().checked).toBe(false)
  })

  it('changing the directory type keeps a filter that was adjusted', () => {
    config = SAVED
    renderSection()
    fireEvent.change(screen.getByLabelText('Directory type'), { target: { value: 'ad' } })
    expect(field('ID attribute').value).toBe('objectGUID')
    expect(field('User filter').value).toBe('(uid={username})')
  })

  it('opens and scrolls into view when linked to from Org Settings', () => {
    const scrollIntoView = vi.fn()
    Element.prototype.scrollIntoView = scrollIntoView
    render(<LdapSection autoExpand />)
    expect(screen.getByRole('button', { expanded: true })).toHaveTextContent('Collapse')
    expect(scrollIntoView).toHaveBeenCalled()
  })
})
