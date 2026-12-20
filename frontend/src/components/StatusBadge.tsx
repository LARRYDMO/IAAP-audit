interface StatusBadgeProps {
  status: string;
  label?: string;
}

export function StatusBadge({ status, label }: StatusBadgeProps) {
  const norm = (status || '').toUpperCase();
  let cls = 'badge-na';
  const readable: Record<string, string> = {
    PASS: 'No issues found', NO_ISSUES_FOUND: 'No issues found',
    MET_CONFIRMED: 'Confirmed', FAIL: 'Issue found', NOT_MET: 'Issue found',
    NEEDS_REVIEW: 'Needs review', NEEDS_VERIFICATION: 'Needs review',
    NOT_TESTED: 'Not tested', NOT_APPLICABLE: 'N/A',
    COMPLETED: 'Complete', RUNNING: 'In progress', FAILED: 'Failed', ERROR: 'Error',
    PARTIAL: 'Partial', PENDING: 'Pending', INTERRUPTED: 'Interrupted',
  };
  let text = label || readable[norm] || status || 'N/A';

  if (
    norm === 'PASS' ||
    norm === 'NO_ISSUES_FOUND' ||
    norm === 'MET_CONFIRMED' ||
    norm === 'MARK_PASS' ||
    norm === 'RESOLVED' ||
    norm === 'COMPLETED'
  ) {
    cls = 'badge-pass';
  } else if (
    norm === 'FAIL' ||
    norm === 'NOT_MET' ||
    norm === 'CONFIRMED_FAIL' ||
    norm === 'CONFIRM_FAIL' ||
    norm === 'P1' ||
    norm === 'HIGH' ||
    norm === 'ERROR' ||
    norm === 'INTERRUPTED' ||
    norm === 'FAILED'
  ) {
    cls = 'badge-fail';
  } else if (
    norm === 'NEEDS_REVIEW' ||
    norm === 'NEEDS_VERIFICATION' ||
    norm === 'PARTIAL' ||
    norm === 'P2' ||
    norm === 'PENDING' ||
    norm === 'RUNNING'
  ) {
    cls = 'badge-warn';
  } else if (norm === 'FALSE_POSITIVE' || norm === 'NOT_APPLICABLE' || norm === 'NOT_TESTED') {
    cls = 'badge-na';
    if (!label && norm === 'NOT_APPLICABLE') text = 'N/A';
  }

  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-semibold tracking-wide whitespace-nowrap ${cls}`}
    >
      {text}
    </span>
  );
}
