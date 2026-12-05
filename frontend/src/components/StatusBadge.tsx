interface StatusBadgeProps {
  status: string;
  label?: string;
}

export function StatusBadge({ status, label }: StatusBadgeProps) {
  const norm = (status || '').toUpperCase();
  let cls = 'badge-na';
  let text = label || status || 'N/A';

  if (
    norm === 'PASS' ||
    norm === 'NO_ISSUES_FOUND' ||
    norm === 'MET_CONFIRMED' ||
    norm === 'MARK_PASS' ||
    norm === 'RESOLVED' ||
    norm === 'COMPLETED'
  ) {
    cls = 'badge-pass';
    if (!label && norm === 'NO_ISSUES_FOUND') text = 'PASS';
    if (!label && norm === 'MET_CONFIRMED') text = 'MET';
  } else if (
    norm === 'FAIL' ||
    norm === 'NOT_MET' ||
    norm === 'CONFIRMED_FAIL' ||
    norm === 'CONFIRM_FAIL' ||
    norm === 'P1' ||
    norm === 'HIGH' ||
    norm === 'ERROR' ||
    norm === 'FAILED'
  ) {
    cls = 'badge-fail';
    if (!label && norm === 'NOT_MET') text = 'FAIL';
  } else if (
    norm === 'NEEDS_REVIEW' ||
    norm === 'NEEDS_VERIFICATION' ||
    norm === 'PARTIAL' ||
    norm === 'P2' ||
    norm === 'PENDING' ||
    norm === 'RUNNING'
  ) {
    cls = 'badge-warn';
    if (!label && norm === 'NEEDS_VERIFICATION') text = 'REVIEW';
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
