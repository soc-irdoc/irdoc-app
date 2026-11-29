import { type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import type { IconType } from 'react-icons'
import {
  FaBuilding, FaClipboardList, FaFileLines, FaHardDrive, FaPlug, FaScroll, FaShieldHalved, FaUserShield, FaUsers,
} from 'react-icons/fa6'

type AdminTab = 'team' | 'org' | 'storage' | 'templates' | 'reports' | 'integrations' | 'audit' | 'sso'

interface AdminShellProps {
  children: ReactNode
  activeTab: AdminTab
  onTabChange: (tab: AdminTab) => void
}

interface SidebarItem {
  id: AdminTab
  icon: IconType
  label: string
}

const SIDEBAR_ITEMS: SidebarItem[] = [
  { id: 'team', icon: FaUsers, label: 'Team' },
  { id: 'org', icon: FaBuilding, label: 'Org Settings' },
  { id: 'storage', icon: FaHardDrive, label: 'Storage' },
  { id: 'templates', icon: FaClipboardList, label: 'Incident Templates' },
  { id: 'reports', icon: FaFileLines, label: 'Report Templates' },
  { id: 'integrations', icon: FaPlug, label: 'Integrations' },
  { id: 'audit', icon: FaScroll, label: 'Audit Log' },
  { id: 'sso', icon: FaUserShield, label: 'SSO' },
]

export function AdminShell({ children, activeTab, onTabChange }: AdminShellProps) {
  const navigate = useNavigate()

  return (
    <div
      style={{
        display: 'flex',
        height: '100vh',
        overflow: 'hidden',
        background: 'var(--bg-base)',
      }}
    >
      {/* Sidebar */}
      <aside
        style={{
          width: 220,
          background: 'var(--bg-surface)',
          borderRight: '1px solid var(--border)',
          display: 'flex',
          flexDirection: 'column',
          flexShrink: 0,
          padding: '16px 0',
        }}
      >
        {/* Header */}
        <div
          style={{
            padding: '0 16px 16px',
            borderBottom: '1px solid var(--border)',
            marginBottom: 8,
          }}
        >
          <button
            onClick={() => navigate('/incidents')}
            style={{
              background: 'none',
              border: 'none',
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              gap: 8,
              color: 'var(--text-muted)',
              fontSize: 12,
              fontWeight: 600,
              padding: 0,
              marginBottom: 12,
            }}
            aria-label="Back to incidents"
          >
            ← Back
          </button>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <FaShieldHalved size={16} aria-hidden="true" />
            <span
              style={{
                fontSize: 14,
                fontWeight: 600,
                color: 'var(--text-primary)',
                fontFamily: 'var(--font-sans)',
              }}
            >
              Admin Panel
            </span>
          </div>
        </div>

        {/* Nav items */}
        <nav style={{ flex: 1, padding: '0 8px' }}>
          {SIDEBAR_ITEMS.map((item) => {
            const isActive = activeTab === item.id
            return (
              <button
                key={item.id}
                onClick={() => onTabChange(item.id)}
                style={{
                  width: '100%',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 10,
                  padding: '9px 12px',
                  borderRadius: 8,
                  border: 'none',
                  background: isActive ? 'var(--accent-dim)' : 'transparent',
                  color: isActive ? 'var(--accent)' : 'var(--text-secondary)',
                  cursor: 'pointer',
                  fontSize: 13,
                  fontWeight: isActive ? 600 : 500,
                  fontFamily: 'var(--font-sans)',
                  textAlign: 'left',
                  marginBottom: 2,
                  transition: 'background-color 0.12s, color 0.12s, border-color 0.12s',
                }}
                aria-label={item.label}
              >
                <item.icon size={15} aria-hidden="true" style={{ flexShrink: 0 }} />
                <span style={{ flex: 1 }}>{item.label}</span>
              </button>
            )
          })}
        </nav>
      </aside>

      {/* Main content */}
      <main
        style={{
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
      >
        {children}
      </main>
    </div>
  )
}
