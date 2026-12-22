import React, { useCallback, useEffect, useState } from "react";
import { fetchGraph, runCorrelation } from "../api/client";
import { GraphData } from "../types/forensics";

interface GraphPageProps {
  selectedCaseId: string | null;
}

export const GraphPage: React.FC<GraphPageProps> = ({ selectedCaseId }) => {
  const [graph, setGraph] = useState<GraphData | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!selectedCaseId) return;
    try {
      setGraph(await fetchGraph(selectedCaseId));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load graph");
    }
  }, [selectedCaseId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!selectedCaseId) {
    return (
      <div className="card">
        <h2 className="section-title">Evidence Relationship Graph</h2>
        <p style={{ color: "var(--text-secondary)" }}>Select a case first.</p>
      </div>
    );
  }

  const handleCorrelate = async () => {
    await runCorrelation(selectedCaseId);
    await load();
  };

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <div>
          <h2 className="section-title" style={{ marginBottom: 0 }}>Evidence Relationship Graph</h2>
          <p style={{ fontSize: "0.82rem", color: "var(--text-secondary)" }}>
            Nodes: {graph?.nodes.length ?? 0} | Provenance-backed Edges: {graph?.edges.length ?? 0}
          </p>
        </div>
        <button
          type="button"
          onClick={handleCorrelate}
          style={{
            padding: "0.55rem 1rem",
            borderRadius: "0.45rem",
            border: "none",
            background: "var(--accent)",
            color: "#0b1120",
            fontWeight: 600,
            cursor: "pointer",
          }}
        >
          Run Correlation Engine
        </button>
      </div>
      {error && <p style={{ color: "var(--danger)" }}>{error}</p>}
      <div className="card">
        <h3 className="section-title">Connected Evidence Edges</h3>
        <div style={{ display: "grid", gap: "0.6rem" }}>
          {(graph?.edges ?? []).map((e) => (
            <div key={e.id} className="dep-card" style={{ display: "grid", gap: "0.25rem" }}>
              <div>
                <strong>{e.source}</strong> —[{e.relationship_type}]→ <strong>{e.target}</strong>
              </div>
              <div style={{ fontSize: "0.8rem", color: "var(--text-secondary)" }}>
                {e.explanation} ({e.method_used} | {e.confidence})
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
