import { useState } from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import { useThemeStore } from '@/stores/themeStore'
import { useLogout } from '@/hooks/useAuth'
import { useAuthStore } from '@/stores/authStore'
import { getInitials } from '@/lib/utils'
import { BrandLogo } from '@/components/common/BrandLogo'
import { VersionBadge } from '@/components/common/VersionBadge'
import type { IconType } from 'react-icons'
import {
  FaAnglesLeft, FaBars, FaBolt, FaBoxArchive, FaBuilding, FaCircleHalfStroke, FaClipboardList, FaFileLines,
  FaGaugeHigh, FaGear, FaHardDrive, FaPlug, FaRightFromBracket, FaScroll,
} from 'react-icons/fa6'

interface NavItem {
  icon: IconType
  label: string
  path: string
}

const NAV_ITEMS: NavItem[] = [
  { icon: FaGaugeHigh, label: 'Overview',  path: '/overview' },
  { icon: FaBolt, label: 'Incidents', path: '/incidents' },
  { icon: FaGear, label: 'Settings', path: '/settings' },
]

const MANAGEMENT_ITEMS: NavItem[] = [
  { icon: FaBuilding, label: 'Org settings', path: '/admin/org' },
  { icon: FaHardDrive, label: 'Storage', path: '/admin/storage' },
  { icon: FaBoxArchive, label: 'Backups', path: '/admin/backups' },
  { icon: FaClipboardList, label: 'Incident templates', path: '/admin/templates' },
  { icon: FaFileLines, label: 'Report templates', path: '/report-templates' },
  { icon: FaPlug, label: 'Integrations', path: '/admin/integrations' },
  { icon: FaScroll, label: 'Audit log', path: '/admin/audit' },
]

/** Nav rows: 36 tall with 2 between them, icons in one 16px column. */
const ROW_HEIGHT = 36
const NAV_WIDTH = 232
const NAV_WIDTH_COLLAPSED = 60

function NavButton({
  icon: NavIcon,
  label,
  active,
  collapsed,
  onClick,
}: {
  icon: IconType
  label: string
  active: boolean
  collapsed: boolean
  onClick: () => void
}) {
  return (
    <button
      onClick={onClick}
      aria-label={label}
      title={collapsed ? label : undefined}
      aria-current={active ? 'page' : undefined}
      className="nav-row"
      data-active={active}
      style={{
        width: '100%',
        height: ROW_HEIGHT,
        borderRadius: 'var(--radius-control)',
        border: 'none',
        color: active ? 'var(--accent)' : 'var(--text-muted)',
        cursor: 'pointer',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'flex-start',
        gap: 12,
        padding: '0 12px',
        position: 'relative',
        flexShrink: 0,
        whiteSpace: 'nowrap',
        overflow: 'hidden',
      }}
    >
      <NavIcon size={16} aria-hidden="true" style={{ flexShrink: 0 }} />
      <span style={{
        fontSize: 13,
        fontFamily: 'var(--font-sans)',
        fontWeight: 500,
        color: active ? 'var(--text-primary)' : 'var(--text-secondary)',
        overflow: 'hidden',
        textOverflow: 'ellipsis',
        opacity: collapsed ? 0 : 1,
        transition: 'opacity var(--dur-fast) var(--ease)',
      }}>
        {label}
      </span>
    </button>
  )
}

export function LeftNav() {
  const navigate = useNavigate()
  const location = useLocation()
  const { toggle } = useThemeStore()
  const logout = useLogout()
  const user = useAuthStore((s) => s.user)

  const [collapsed, setCollapsed] = useState<boolean>(
    () => localStorage.getItem('nav-collapsed') === 'true'
  )

  function toggleCollapsed() {
    const next = !collapsed
    setCollapsed(next)
    localStorage.setItem('nav-collapsed', String(next))
  }

  const navWidth = collapsed ? NAV_WIDTH_COLLAPSED : NAV_WIDTH

  return (
    <nav
      style={{
        width: navWidth,
        background: 'var(--bg-surface)',
        borderRight: '1px solid var(--border)',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'stretch',
        padding: '16px 8px',
        gap: 2,
        flexShrink: 0,
        zIndex: 100,
        transition: 'width var(--dur-base) var(--ease)',
        overflow: 'hidden',
      }}
    >
      {/* Logo row */}
      <div style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'flex-start',
        gap: 12,
        flexShrink: 0,
        height: 40,
        padding: '0 4px',
        marginBottom: 16,
      }}>
        <BrandLogo
          size={36}
          title="IRDoc"
          onClick={() => navigate('/overview')}
          style={{ cursor: 'pointer' }}
        />

        {!collapsed && (
          <span style={{
            fontFamily: 'var(--font-sans)',
            fontWeight: 600,
            fontSize: 16,
            color: 'var(--text-primary)',
          }}>
            IRDoc
          </span>
        )}
      </div>

      {/* Collapse toggle - nav item at top, above all other items */}
      <button
        onClick={toggleCollapsed}
        aria-label={collapsed ? 'Expand navigation' : 'Collapse navigation'}
        title={collapsed ? 'Expand navigation' : 'Collapse navigation'}
        className="nav-row"
        style={{
          width: '100%',
          height: ROW_HEIGHT,
          borderRadius: 'var(--radius-control)',
          border: 'none',
          color: 'var(--text-muted)',
          cursor: 'pointer',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'flex-start',
          gap: 12,
          padding: '0 12px',
          flexShrink: 0,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          marginBottom: 8,
        }}
      >
        {collapsed
          ? <FaBars size={16} aria-hidden="true" style={{ flexShrink: 0 }} />
          : <FaAnglesLeft size={16} aria-hidden="true" style={{ flexShrink: 0 }} />}
        <span style={{
          fontSize: 13,
          fontFamily: 'var(--font-sans)',
          fontWeight: 500,
          color: 'var(--text-muted)',
          opacity: collapsed ? 0 : 1,
          transition: 'opacity var(--dur-fast) var(--ease)',
        }}>
          Collapse
        </span>
      </button>

      {/* Nav Items */}
      {NAV_ITEMS.map((item) => (
        <NavButton
          key={item.path}
          icon={item.icon}
          label={item.label}
          active={location.pathname.startsWith(item.path)}
          collapsed={collapsed}
          onClick={() => navigate(item.path)}
        />
      ))}

      {/* Management section - admin only */}
      {user?.role === 'admin' && (
        <>
          <div style={{
            margin: collapsed ? '16px 8px 8px' : '24px 12px 8px',
            borderTop: collapsed ? '1px solid var(--border)' : 'none',
          }}>
            {!collapsed && (
              <span style={{
                fontSize: 12,
                fontWeight: 500,
                color: 'var(--text-muted)',
                fontFamily: 'var(--font-sans)',
                display: 'block',
              }}>
                Management
              </span>
            )}
          </div>
          {MANAGEMENT_ITEMS.map((item) => (
            <NavButton
              key={item.path}
              icon={item.icon}
              label={item.label}
              active={location.pathname === item.path}
              collapsed={collapsed}
              onClick={() => navigate(item.path)}
            />
          ))}
        </>
      )}

      <div style={{ flex: 1 }} />

      {/* Theme toggle */}
      <NavButton
        icon={FaCircleHalfStroke}
        label="Toggle theme"
        active={false}
        collapsed={collapsed}
        onClick={toggle}
      />

      {/* User avatar */}
      <button
        onClick={() => navigate('/settings')}
        aria-label="Profile"
        title={user?.full_name ?? 'Profile'}
        className="nav-row"
        style={{
          height: ROW_HEIGHT,
          width: '100%',
          borderRadius: 'var(--radius-control)',
          border: 'none',
          cursor: 'pointer',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'flex-start',
          // 22px avatar centred on the 16px icon column, label on the same line as the others
          gap: 9,
          padding: '0 9px',
          flexShrink: 0,
          overflow: 'hidden',
          whiteSpace: 'nowrap',
        }}
      >
        <div style={{
          width: 22,
          height: 22,
          borderRadius: '50%',
          background: 'var(--bg-elevated)',
          border: '1px solid var(--border)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          fontSize: 11,
          fontWeight: 500,
          color: 'var(--text-secondary)',
          flexShrink: 0,
        }}>
          {user ? getInitials(user.full_name) : '?'}
        </div>
        <span style={{
          fontSize: 13,
          fontFamily: 'var(--font-sans)',
          fontWeight: 500,
          color: 'var(--text-secondary)',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          opacity: collapsed ? 0 : 1,
          transition: 'opacity var(--dur-fast) var(--ease)',
        }}>
          {user?.full_name ?? 'Profile'}
        </span>
      </button>

      {/* Logout */}
      <NavButton
        icon={FaRightFromBracket}
        label="Sign out"
        active={false}
        collapsed={collapsed}
        onClick={() => logout.mutate()}
      />

      {/* Version */}
      <div style={{ display: 'flex', justifyContent: 'center', padding: '8px 0 0', flexShrink: 0 }}>
        <VersionBadge compact={collapsed} />
      </div>
    </nav>
  )
}
