import React, { useCallback, useEffect, useState } from "react";
import { createCase, fetchCases } from "../api/client";
import { CaseItem } from "../types/forensics";

interface CasesPageProps {
  selectedCaseId: string | null;
  onSelectCase: (caseId: string) => void;
}

export const CasesPage: React.FC<CasesPageProps> = ({ selectedCaseId, onSelectCase }) => {
  const [cases, setCases] = useState<CaseItem[]>([]);
  const [caseNumber, setCaseNumber] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await fetchCases();
      setCases(data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load cases");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!caseNumber.trim() || !title.trim()) return;
    setLoading(true);
    try {
      const created = await createCase({
        case_number: caseNumber.trim(),
        title: title.trim(),
        description: description.trim() || undefined,
      });
      setCaseNumber("");
      setTitle("");
      setDescription("");
      onSelectCase(created.id);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create case");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ display: "grid", gap: "1.5rem" }}>
      <div className="card">
        <h2 className="section-title">Create Forensic Case</h2>
        {error && <p style={{ color: "var(--danger)", marginBottom: "0.75rem" }}>{error}</p>}
        <form onSubmit={handleSubmit} style={{ display: "grid", gap: "0.75rem", maxWidth: 520 }}>
          <input
            placeholder="Case Number (e.g., CASE-2026-001)"
            value={caseNumber}
            onChange={(e) => setCaseNumber(e.target.value)}
            required
            style={{
              padding: "0.55rem 0.75rem",
              borderRadius: "0.45rem",
              border: "1px solid var(--border-color)",
              background: "var(--bg-secondary)",
              color: "var(--text-primary)",
            }}
          />
          <input
            placeholder="Case Title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            required
            style={{
              padding: "0.55rem 0.75rem",
              borderRadius: "0.45rem",
              border: "1px solid var(--border-color)",
              background: "var(--bg-secondary)",
              color: "var(--text-primary)",
            }}
          />
          <textarea
            placeholder="Case description / authorization notes"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={3}
            style={{
              padding: "0.55rem 0.75rem",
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
              padding: "0.6rem 1rem",
              borderRadius: "0.45rem",
              border: "none",
              background: "var(--accent)",
              color: "#0b1120",
              fontWeight: 600,
              cursor: "pointer",
              width: "fit-content",
            }}
          >
            {loading ? "Creating..." : "Create Case"}
          </button>
        </form>
      </div>

      <div className="card">
        <h2 className="section-title">Cases ({cases.length})</h2>
        {cases.length === 0 ? (
          <p style={{ color: "var(--text-secondary)", fontSize: "0.9rem" }}>
            No cases created yet.
          </p>
        ) : (
          <div style={{ display: "grid", gap: "0.75rem" }}>
            {cases.map((c) => (
              <div
                key={c.id}
                onClick={() => onSelectCase(c.id)}
                style={{
                  padding: "0.9rem",
                  borderRadius: "0.55rem",
                  border:
                    selectedCaseId === c.id
                      ? "1px solid var(--accent)"
                      : "1px solid var(--border-color)",
                  background: "var(--bg-secondary)",
                  cursor: "pointer",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                }}
              >
                <div>
                  <div style={{ fontWeight: 600 }}>
                    {c.case_number} — {c.title}
                  </div>
                  {c.description && (
                    <div style={{ fontSize: "0.82rem", color: "var(--text-secondary)", marginTop: "0.2rem" }}>
                      {c.description}
                    </div>
                  )}
                </div>
                <span className="badge ok">{c.status}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
