import React, { useState } from "react";
import { askInvestigation } from "../api/client";
import { FindingItem } from "../types/forensics";

interface InvestigationPageProps {
  selectedCaseId: string | null;
}

export const InvestigationPage: React.FC<InvestigationPageProps> = ({ selectedCaseId }) => {
  const [question, setQuestion] = useState("");
  const [findings, setFindings] = useState<FindingItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!selectedCaseId) {
    return (
      <div className="card">
        <h2 className="section-title">AI Investigation Workspace</h2>
        <p style={{ color: "var(--text-secondary)" }}>Select a case first.</p>
      </div>
    );
  }

  const handleAsk = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!question.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const res = await askInvestigation(selectedCaseId, question.trim());
      setFindings(res.findings);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Investigation query failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <div className="card">
        <h2 className="section-title">Ask Specialist AI Agents</h2>
        {error && <p style={{ color: "var(--danger)", marginBottom: "0.75rem" }}>{error}</p>}
        <form onSubmit={handleAsk} style={{ display: "flex", gap: "0.75rem" }}>
          <input
            placeholder="e.g., Summarize the conversations and identify unusual terminology..."
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            style={{
              flex: 1,
              padding: "0.6rem 0.85rem",
              borderRadius: "0.45rem",
              border: "1px solid var(--border-color)",
              background: "var(--bg-secondary)",
              color: "var(--text-primary)",
            }}
          />
          <button
            type="submit"
            disabled={loading}
            style={{
              padding: "0.6rem 1.1rem",
              borderRadius: "0.45rem",
              border: "none",
              background: "var(--accent)",
              color: "#0b1120",
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            {loading ? "Analyzing..." : "Investigate"}
          </button>
        </form>
      </div>

      {findings.map((f) => (
        <div key={f.id} className="card" style={{ display: "grid", gap: "0.5rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <strong>{f.agent_name}</strong>
            <span className="badge ok">
              {f.validation_status} | {f.examiner_decision}
            </span>
          </div>
          <p>{f.neutral_observation}</p>
          <div style={{ fontSize: "0.82rem", color: "var(--text-secondary)" }}>
            <strong>Source Refs:</strong> {f.exact_source_references_json.join(", ") || "None"}
          </div>
          <div style={{ fontSize: "0.82rem", color: "var(--text-secondary)" }}>
            <strong>Alternative Explanations:</strong>{" "}
            {f.alternative_explanations_json.join(" | ") || "None"}
          </div>
          <div style={{ fontSize: "0.8rem", color: "var(--warning)" }}>
            <strong>Limitations:</strong> {f.limitations}
          </div>
        </div>
      ))}
    </div>
  );
};
