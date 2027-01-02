/**
 * Custom React Flow node types for the investigation graph.
 * All node types share the same base layout - only icon and color differ.
 */
import { Handle, Position, type NodeProps } from '@xyflow/react'
import type { IconType } from 'react-icons'
import { FaBox } from 'react-icons/fa6'
import type { GraphNodeData } from '@/types/graph'
import { NODE_TYPE_ICONS, IOC_STATUS_COLORS, ASSET_STATUS_COLORS } from '@/types/graph'

const ENTRY_TYPE_COLORS: Record<string, string> = {
  detection:   'var(--red)',
  containment: 'var(--yellow)',
  evidence:    'var(--purple)',
  analysis:    'var(--blue)',
  comms:       'var(--green)',
  note:        'var(--text-muted)',
  remediation: 'var(--accent)',
  recovery:    'var(--teal)',
  validation:  'var(--indigo)',
  decision:    'var(--pink)',
  impact:      'var(--rose)',
  closure:     'var(--text-secondary)',
}

// ── Base Node Layout ──────────────────────────────────────────────────────────

function BaseNode({
  icon: Icon,
  label,
  color,
  subtitle,
  badge,
  selected,
}: {
  icon: IconType
  label: string
  color: string
  subtitle?: string
  badge?: string
  selected?: boolean
}) {
  return (
    <div
      style={{
        background: 'var(--bg-surface)',
        border: `1px solid ${selected ? 'var(--accent)' : `color-mix(in srgb, ${color} 55%, var(--border))`}`,
        borderRadius: 'var(--radius-control)',
        padding: '8px 12px',
        minWidth: 140,
        maxWidth: 220,
        boxShadow: selected ? '0 0 0 3px var(--accent-dim)' : 'none',
        cursor: 'pointer',
        transition: 'border-color var(--dur-fast) var(--ease), box-shadow var(--dur-fast) var(--ease)',
      }}
    >
      <Handle type="target" position={Position.Top} style={{ background: color }} />

      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <Icon size={16} aria-hidden="true" style={{ flexShrink: 0, color }} />
        <div style={{ flex: 1, overflow: 'hidden' }}>
          <p
            style={{
              fontSize: 12,
              fontWeight: 500,
              color: 'var(--text-primary)',
              fontFamily: 'var(--font-mono)',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {label}
          </p>
          {subtitle && (
            <p style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 2, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{subtitle}</p>
          )}
        </div>
        {badge && (
          <span
            style={{
              fontSize: 11,
              fontFamily: 'var(--font-mono)',
              fontVariantNumeric: 'tabular-nums',
              padding: '1px 6px',
              borderRadius: 4,
              background: `color-mix(in srgb, ${color} 15%, transparent)`,
              color,
              flexShrink: 0,
            }}
          >
            {badge}
          </span>
        )}
      </div>

      <Handle type="source" position={Position.Bottom} style={{ background: color }} />
    </div>
  )
}

// ── IOC Node Types ────────────────────────────────────────────────────────────

function IOCNodeBase({ data, selected, nodeType }: NodeProps & { nodeType: string }) {
  const d = data as unknown as GraphNodeData
  const icon = NODE_TYPE_ICONS[nodeType] ?? FaBox
  const color = IOC_STATUS_COLORS[d.status ?? 'active'] ?? 'var(--red)'
  const badge = d.confidence !== undefined ? `${d.confidence}%` : undefined

  return <BaseNode icon={icon} label={d.label} color={color} subtitle={d.status} badge={badge} selected={selected} />
}

export function IOCIPNode(props: NodeProps) { return <IOCNodeBase {...props} nodeType="ioc_ip" /> }
export function IOCDomainNode(props: NodeProps) { return <IOCNodeBase {...props} nodeType="ioc_domain" /> }
export function IOCEmailNode(props: NodeProps) { return <IOCNodeBase {...props} nodeType="ioc_email" /> }
export function IOCURLNode(props: NodeProps) { return <IOCNodeBase {...props} nodeType="ioc_url" /> }
export function IOCHashNode(props: NodeProps) { return <IOCNodeBase {...props} nodeType="ioc_hash" /> }
export function IOCFileNode(props: NodeProps) { return <IOCNodeBase {...props} nodeType="ioc_file" /> }
export function IOCUsernameNode(props: NodeProps) { return <IOCNodeBase {...props} nodeType="ioc_username" /> }

// ── Event Node ────────────────────────────────────────────────────────────────

export function EventNode({ data, selected }: NodeProps) {
  const d = data as unknown as GraphNodeData
  const color = ENTRY_TYPE_COLORS[d.entry_type ?? ''] ?? 'var(--text-muted)'
  const icon = NODE_TYPE_ICONS['event']
  const subtitle = d.entry_type
  return <BaseNode icon={icon} label={d.label} color={color} subtitle={subtitle} selected={selected} />
}

// ── Evidence Node ─────────────────────────────────────────────────────────────

export function EvidenceNode({ data, selected }: NodeProps) {
  const d = data as unknown as GraphNodeData
  return (
    <BaseNode
      icon={NODE_TYPE_ICONS['evidence']}
      label={d.label}
      color="var(--purple)"
      subtitle={d.sha256 ? `SHA-256 ${d.sha256}` : undefined}
      selected={selected}
    />
  )
}

// ── Asset Node ────────────────────────────────────────────────────────────────

function AssetNodeBase({ data, selected, nodeType }: NodeProps & { nodeType: string }) {
  const d = data as unknown as GraphNodeData
  const icon = NODE_TYPE_ICONS[nodeType] ?? FaBox
  const color = ASSET_STATUS_COLORS[d.status ?? 'suspected'] ?? 'var(--yellow)'
  const badge = d.criticality as string | undefined

  return (
    <BaseNode
      icon={icon}
      label={d.label}
      color={color}
      subtitle={d.status}
      badge={badge}
      selected={selected}
    />
  )
}

export function AssetHostNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_host" /> }
export function AssetServerNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_server" /> }
export function AssetWorkstationNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_workstation" /> }
export function AssetLaptopNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_laptop" /> }
export function AssetMobileNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_mobile" /> }
export function AssetNetworkDeviceNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_network_device" /> }
export function AssetAccountNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_account" /> }
export function AssetServiceAccountNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_service_account" /> }
export function AssetFileNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_file" /> }
export function AssetDirectoryNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_directory" /> }
export function AssetUrlNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_url" /> }
export function AssetEmailAddressNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_email_address" /> }
export function AssetDatabaseNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_database" /> }
export function AssetApplicationNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_application" /> }
export function AssetCloudResourceNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_cloud_resource" /> }
export function AssetOtherNode(props: NodeProps) { return <AssetNodeBase {...props} nodeType="asset_other" /> }

// ── Node type map for React Flow ──────────────────────────────────────────────
// Not a component export, so Fast Refresh can't isolate it - the whole module
// remounts on edit here, same as any other non-component constant a React Flow
// setup needs colocated with its node components.
// eslint-disable-next-line react-refresh/only-export-components
export const NODE_TYPES = {
  ioc_ip:                IOCIPNode,
  ioc_domain:            IOCDomainNode,
  ioc_email:             IOCEmailNode,
  ioc_url:               IOCURLNode,
  ioc_hash:              IOCHashNode,
  ioc_file:              IOCFileNode,
  ioc_username:          IOCUsernameNode,
  event:                 EventNode,
  evidence:              EvidenceNode,
  asset_host:            AssetHostNode,
  asset_server:          AssetServerNode,
  asset_workstation:     AssetWorkstationNode,
  asset_laptop:          AssetLaptopNode,
  asset_mobile:          AssetMobileNode,
  asset_network_device:  AssetNetworkDeviceNode,
  asset_account:         AssetAccountNode,
  asset_service_account: AssetServiceAccountNode,
  asset_file:            AssetFileNode,
  asset_directory:       AssetDirectoryNode,
  asset_url:             AssetUrlNode,
  asset_email_address:   AssetEmailAddressNode,
  asset_database:        AssetDatabaseNode,
  asset_application:     AssetApplicationNode,
  asset_cloud_resource:  AssetCloudResourceNode,
  asset_other:           AssetOtherNode,
}
