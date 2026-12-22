import React, { useEffect, useState } from "react";
import { fetchTimeline } from "../api/client";
import { TimelineEventItem } from "../types/forensics";

interface TimelinePageProps {
  selectedCaseId: string | null;
}

export const TimelinePage: React.FC<TimelinePageProps> = ({ selectedCaseId }) => {
  const [events, setEvents] = useState<TimelineEventItem[]>([]);

  useEffect(() => {
    if (!selectedCaseId) return;
    void fetchTimeline(selectedCaseId).then(setEvents).catch(() => {});
  }, [selectedCaseId]);

  if (!selectedCaseId) {
    return (
      <div className="card">
        <h2 className="section-title">Timeline</h2>
        <p style={{ color: "var(--text-secondary)" }}>Select a case first.</p>
      </div>
    );
  }

  return (
    <div className="card">
      <h2 className="section-title">Chronological Timeline ({events.length} events)</h2>
      <div style={{ display: "grid", gap: "0.65rem" }}>
        {events.map((ev) => (
          <div key={ev.id} className="dep-card" style={{ display: "grid", gap: "0.25rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <strong>{ev.timestamp_raw || ev.timestamp_utc}</strong>
              <span className="badge ok">{ev.timestamp_type}</span>
            </div>
            <div>{ev.description}</div>
            <div style={{ fontSize: "0.78rem", color: "var(--text-secondary)" }}>
              Source Ref: {ev.original_source_record_id}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
