import { useTasks, useUpdateTask } from '@/hooks/useTasks'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { ProgressBar } from '@/components/common/ProgressBar'
import { PRIORITY_COLORS } from '@/types/task'
import type { Task } from '@/types/task'
import { FaCheck } from 'react-icons/fa6'

interface TasksPanelProps {
  incidentId: string
}

export function TasksPanel({ incidentId }: TasksPanelProps) {
  const { data: tasks = [], isLoading } = useTasks(incidentId)
  const updateTask = useUpdateTask(incidentId)

  const done = tasks.filter((t) => t.status === 'done').length
  const progress = tasks.length > 0 ? Math.round((done / tasks.length) * 100) : 0

  // Group by phase
  const groups = tasks.reduce<Record<string, Task[]>>((acc, task) => {
    const phase = task.phase || 'General'
    if (!acc[phase]) acc[phase] = []
    acc[phase].push(task)
    return acc
  }, {})

  function toggleTask(task: Task) {
    const newStatus = task.status === 'done' ? 'pending' : 'done'
    updateTask.mutate({ taskId: task.id, payload: { status: newStatus } })
  }

  return (
    <aside
      style={{
        width: 280,
        background: 'var(--bg-surface)',
        borderLeft: '1px solid var(--border)',
        display: 'flex',
        flexDirection: 'column',
        flexShrink: 0,
        overflow: 'hidden',
      }}
    >
      {/* Header */}
      <div
        style={{
          padding: '0 16px',
          height: 48,
          borderBottom: '1px solid var(--border)',
          display: 'flex',
          alignItems: 'center',
          gap: 8,
        }}
      >
        <h2 style={{ fontSize: 14, fontWeight: 600, flex: 1, color: 'var(--text-primary)' }}>
          Tasks
        </h2>
        <span
          style={{
            fontSize: 12,
            color: 'var(--text-muted)',
            fontFamily: 'var(--font-mono)',
            fontVariantNumeric: 'tabular-nums',
          }}
        >
          {done}/{tasks.length}
        </span>
      </div>

      {/* Progress bar */}
      <div style={{ padding: '12px 16px', borderBottom: '1px solid var(--border-subtle)' }}>
        <ProgressBar
          value={progress}
          color={progress === 100 ? 'var(--green)' : 'var(--accent)'}
        />
        <p style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 8, fontVariantNumeric: 'tabular-nums' }}>
          {progress}% complete
        </p>
      </div>

      {/* Task list */}
      <div style={{ flex: 1, overflowY: 'auto', padding: '12px 8px' }}>
        {isLoading ? (
          <div className="flex justify-center py-8">
            <LoadingSpinner size="sm" />
          </div>
        ) : tasks.length === 0 ? (
          <p style={{ fontSize: 12, color: 'var(--text-muted)', padding: '16px 4px' }}>
            No tasks for this incident.
          </p>
        ) : (
          Object.entries(groups).map(([phase, phaseTasks]) => (
            <div key={phase} style={{ marginBottom: 16 }}>
              <p
                style={{
                  fontSize: 12,
                  fontWeight: 500,
                  color: 'var(--text-muted)',
                  textTransform: 'capitalize',
                  marginBottom: 4,
                  padding: '0 8px',
                }}
              >
                {phase}
              </p>
              {phaseTasks
                .sort((a, b) => a.sort_order - b.sort_order)
                .map((task) => (
                  <button
                    key={task.id}
                    type="button"
                    role="checkbox"
                    aria-checked={task.status === 'done'}
                    className="task-row"
                    onClick={() => toggleTask(task)}
                    style={{
                      display: 'flex',
                      alignItems: 'flex-start',
                      gap: 12,
                      width: '100%',
                      padding: 8,
                      border: 'none',
                      borderRadius: 'var(--radius-control)',
                      textAlign: 'left',
                      cursor: 'pointer',
                    }}
                  >
                    {/* Checkbox */}
                    <span
                      aria-hidden="true"
                      style={{
                        width: 16,
                        height: 16,
                        borderRadius: 4,
                        border: `1px solid ${task.status === 'done' ? 'var(--green)' : 'var(--text-muted)'}`,
                        background: task.status === 'done' ? 'var(--green)' : 'transparent',
                        flexShrink: 0,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        marginTop: 2,
                        transition: 'background-color var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease)',
                        color: '#fff',
                      }}
                    >
                      {task.status === 'done' && <FaCheck size={10} />}
                    </span>

                    {/* Text */}
                    <span
                      style={{
                        fontSize: 13,
                        lineHeight: 1.5,
                        flex: 1,
                        textDecoration: task.status === 'done' ? 'line-through' : 'none',
                        color: task.status === 'done' ? 'var(--text-muted)' : 'var(--text-primary)',
                      }}
                    >
                      {task.title}
                    </span>

                    {/* Priority */}
                    <span
                      className={`chip ${PRIORITY_COLORS[task.priority]}`}
                      style={{ marginLeft: 'auto', marginTop: 1 }}
                    >
                      {task.priority.toUpperCase()}
                    </span>
                  </button>
                ))}
            </div>
          ))
        )}
      </div>
    </aside>
  )
}
