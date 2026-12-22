import React, { useCallback, useEffect, useState } from "react";
import { fetchTerminology, reviewTerminology } from "../api/client";
import { TerminologyItem } from "../types/forensics";

interface TerminologyPageProps {
  selectedCaseId: string | null;
}

export const TerminologyPage: React.FC<TerminologyPageProps> = ({ selectedCaseId }) => {
  const [terms, setTerms] = useState<TerminologyItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!selectedCaseId) return;
    try {
      setTerms(await fetchTerminology(selectedCaseId));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load terminology");
    }
  }, [selectedCaseId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!selectedCaseId) {
    return (
      <div className="card">
        <h2 className="section-title">Terminology Explorer</h2>
        <p style={{ color: "var(--text-secondary)" }}>Select a case first.</p>
      </div>
    );
  }

  const handleReview = async (id: string, status: string) => {
    await reviewTerminology(id, status);
    await load();
  };

  return (
    <div className="card">
      <h2 className="section-title">Contextual Terminology Candidates ({terms.length})</h2>
      {error && <p style={{ color: "var(--danger)" }}>{error}</p>}
      <div style={{ display: "grid", gap: "0.75rem" }}>
        {terms.map((t) => (
          <div key={t.id} className="dep-card" style={{ display: "grid", gap: "0.4rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div>
                <strong>{t.term}</strong> ({t.language || "unknown"}) — freq: {t.frequency}
              </div>
              <span className="badge ok">{t.review_status}</span>
            </div>
            <div style={{ fontSize: "0.82rem", color: "var(--text-secondary)" }}>
              <strong>Possible meanings:</strong> {t.possible_meanings_json.join(", ")}
            </div>
            <div style={{ fontSize: "0.82rem", color: "var(--text-secondary)" }}>
              <strong>Benign alternatives:</strong> {t.alternative_interpretations_json.join(" | ")}
            </div>
            <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.35rem" }}>
              <button
                type="button"
                onClick={() => handleReview(t.id, "accepted")}
                className="badge ok"
                style={{ border: "none", cursor: "pointer" }}
              >
                Accept
              </button>
              <button
                type="button"
                onClick={() => handleReview(t.id, "rejected")}
                className="badge err"
                style={{ border: "none", cursor: "pointer" }}
              >
                Reject
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
