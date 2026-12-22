import React, { useCallback, useEffect, useState } from "react";
import { fetchFindings, generateReport, reviewFinding } from "../api/client";
import { FindingItem } from "../types/forensics";

interface FindingsPageProps {
  selectedCaseId: string | null;
}

export const FindingsPage: React.FC<FindingsPageProps> = ({ selectedCaseId }) => {
  const [findings, setFindings] = useState<FindingItem[]>([]);
  const [reportMd, setReportMd] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!selectedCaseId) return;
    setFindings(await fetchFindings(selectedCaseId));
  }, [selectedCaseId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!selectedCaseId) {
    return (
      <div className="card">
        <h2 className="section-title">Findings & Reports</h2>
        <p style={{ color: "var(--text-secondary)" }}>Select a case first.</p>
      </div>
    );
  }

  const handleDecision = async (id: string, decision: string) => {
    await reviewFinding(id, decision);
    await load();
  };

  const handleGenerateReport = async () => {
    const res = await generateReport(selectedCaseId);
    setReportMd(res.markdown_content);
  };

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h2 className="section-title" style={{ marginBottom: 0 }}>
          Examiner Findings Review ({findings.length})
        </h2>
        <button
          type="button"
          onClick={handleGenerateReport}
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
          Generate Draft Report
        </button>
      </div>

      {findings.map((f) => (
        <div key={f.id} className="card" style={{ display: "grid", gap: "0.5rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between" }}>
            <strong>{f.investigation_question}</strong>
            <span className="badge ok">{f.examiner_decision}</span>
          </div>
          <p>{f.neutral_observation}</p>
          <div style={{ fontSize: "0.8rem", color: "var(--text-secondary)" }}>
            Refs: {f.exact_source_references_json.join(", ")} | Agent: {f.agent_name}
          </div>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            <button
              type="button"
              onClick={() => handleDecision(f.id, "accepted")}
              className="badge ok"
              style={{ border: "none", cursor: "pointer" }}
            >
              Accept
            </button>
            <button
              type="button"
              onClick={() => handleDecision(f.id, "rejected")}
              className="badge err"
              style={{ border: "none", cursor: "pointer" }}
            >
              Reject
            </button>
          </div>
        </div>
      ))}

      {reportMd && (
        <div className="card">
          <h3 className="section-title">Generated Draft Report (Markdown)</h3>
          <pre style={{ whiteSpace: "pre-wrap", fontSize: "0.82rem", color: "var(--text-secondary)" }}>
            {reportMd}
          </pre>
        </div>
      )}
    </div>
  );
};
