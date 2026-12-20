import { useEffect, useState } from 'react';
import type { ScanStreamEvent } from './types';

export function useScanProgress(scanId: number | null, onFinished: (event: ScanStreamEvent) => void) {
  const [logs, setLogs] = useState<ScanStreamEvent[]>([]);
  const [reconnecting, setReconnecting] = useState(false);

  useEffect(() => {
    setLogs([]);
    setReconnecting(false);
    if (scanId === null) return;
    let stopped = false;
    let stream: EventSource;
    let retry: number | undefined;
    let lastId = 0;

    const connect = () => {
      const source = new EventSource(`/api/scans/${scanId}/stream`);
      stream = source;
      source.onmessage = ({ data }) => {
        if (stopped || source !== stream) return;
        let event: ScanStreamEvent;
        try { event = JSON.parse(data); } catch { return; }
        if (event?.scan_id !== scanId) return;
        setReconnecting(false);
        // Each connection replays the latest history. Only append new events.
        if (event.event_id !== undefined) {
          if (event.event_id <= lastId) return;
          lastId = event.event_id;
        }
        setLogs((previous) => [...previous.slice(-149), event]);
        if (['completed', 'failed', 'error', 'interrupted'].includes(event.status)) {
          stopped = true;
          source.close();
          onFinished(event);
        }
      };
      source.onopen = () => setReconnecting(false);
      source.onerror = () => {
        if (stopped || source !== stream) return;
        setReconnecting(true);
        // EventSource reconnects automatically except after a terminal HTTP error.
        if (source.readyState === EventSource.CLOSED) retry = window.setTimeout(connect, 3000);
      };
    };
    connect();
    return () => {
      stopped = true;
      window.clearTimeout(retry);
      stream.close();
    };
  }, [scanId, onFinished]);

  const events = logs.at(-1)?.scan_id === scanId ? logs : [];
  const latest = events.at(-1);
  const running = scanId !== null && (!latest || latest.status === 'running');
  return { scanId, latest, logs: events, running, reconnecting };
}
