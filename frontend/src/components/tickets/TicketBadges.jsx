const STATUS_STYLES = {
  New: 'bg-sky-50 text-sky-700 ring-sky-200',
  Open: 'bg-blue-50 text-blue-700 ring-blue-200',
  'In Progress': 'bg-indigo-50 text-indigo-700 ring-indigo-200',
  'Waiting on Customer': 'bg-amber-50 text-amber-800 ring-amber-200',
  Resolved: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  Closed: 'bg-slate-100 text-slate-700 ring-slate-200',
};

const PRIORITY_STYLES = {
  Urgent: 'bg-red-50 text-red-700 ring-red-200',
  High: 'bg-orange-50 text-orange-700 ring-orange-200',
  Medium: 'bg-amber-50 text-amber-800 ring-amber-200',
  Low: 'bg-slate-100 text-slate-600 ring-slate-200',
};

export function StatusBadge({ status }) {
  const tone = STATUS_STYLES[status] || 'bg-slate-100 text-slate-700 ring-slate-200';
  return (
    <span
      className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${tone}`}
    >
      {status}
    </span>
  );
}

export function PriorityBadge({ priority }) {
  const tone = PRIORITY_STYLES[priority] || 'bg-slate-100 text-slate-600 ring-slate-200';
  return (
    <span
      className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${tone}`}
    >
      {priority}
    </span>
  );
}

export function SlaTimerBadge({ ticket, isStaff = false }) {
  if (!ticket) return null;

  if (ticket.status === 'Closed') {
    return (
      <span className="inline-flex items-center rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600 ring-1 ring-inset ring-slate-200">
        SLA Closed
      </span>
    );
  }

  if (ticket.status === 'Resolved') {
    return (
      <span className="inline-flex items-center rounded-md bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700 ring-1 ring-inset ring-emerald-200">
        SLA Stopped
      </span>
    );
  }

  if (ticket.sla_paused_at) {
    return (
      <span className="inline-flex items-center rounded-md bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800 ring-1 ring-inset ring-amber-200">
        SLA Paused
      </span>
    );
  }

  if (isStaff && (ticket.first_response_breached_at || ticket.resolution_breached_at)) {
    const label = ticket.escalated_at ? 'SLA Breached · Escalated' : 'SLA Breached';
    return (
      <span className="inline-flex items-center rounded-md bg-red-50 px-2 py-0.5 text-xs font-medium text-red-700 ring-1 ring-inset ring-red-200">
        {label}
      </span>
    );
  }

  return (
    <span className="inline-flex items-center rounded-md bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700 ring-1 ring-inset ring-emerald-200">
      SLA Active
    </span>
  );
}
