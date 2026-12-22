import React from "react";
import { HealthResponse } from "../types/health";

interface DashboardPageProps {
  health: HealthResponse | null;
  healthError: string | null;
  onRefresh: () => void;
}

const METRIC_PLACEHOLDERS = [
  { label: "Total Cases", value: 0 },
  { label: "Total Extractions", value: 0 },
  { label: "Evidence Records", value: 0 },
  { label: "Messages Processed", value: 0 },
  { label: "Media & Documents", value: 0 },
  { label: "Pending Review Findings", value: 0 },
];

export const DashboardPage: React.FC<DashboardPageProps> = ({
  health,
  healthError,
  onRefresh,
}) => {
  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "1.25rem" }}>
        <h1 style={{ fontSize: "1.35rem", fontWeight: 700 }}>Investigation Overview</h1>
        <button
          type="button"
          onClick={onRefresh}
          style={{
            background: "var(--bg-card)",
            color: "var(--text-primary)",
            border: "1px solid var(--border-color)",
            borderRadius: "0.5rem",
            padding: "0.45rem 0.9rem",
            cursor: "pointer",
            fontSize: "0.85rem",
          }}
        >
          Refresh Health
        </button>
      </div>

      <div className="grid-cards">
        {METRIC_PLACEHOLDERS.map((metric) => (
          <div key={metric.label} className="card">
            <div className="card-label">{metric.label}</div>
            <div className="card-value">{metric.value}</div>
          </div>
        ))}
      </div>

      <div className="card">
        <h2 className="section-title">Local Infrastructure & AI Gateway Status</h2>
        {healthError && (
          <p style={{ color: "var(--danger)", marginBottom: "1rem", fontSize: "0.9rem" }}>
            Unable to reach FastAPI backend: {healthError}
          </p>
        )}
        {health && (
          <>
            <p style={{ color: "var(--text-secondary)", fontSize: "0.85rem", marginBottom: "1rem" }}>
              LLM Provider: <strong>{health.llm_provider}</strong> | Default Model:{" "}
              <strong>{health.llm_default_model}</strong> | Embeddings:{" "}
              <strong>{health.embedding_model}</strong>
            </p>
            <div className="dep-grid">
              {Object.entries(health.dependencies).map(([name, info]) => (
                <div key={name} className="dep-card">
                  <div>
                    <div style={{ fontWeight: 600, textTransform: "capitalize" }}>{name}</div>
                    <div style={{ fontSize: "0.78rem", color: "var(--text-secondary)", marginTop: "0.2rem" }}>
                      {info.detail || "No detail"}
                    </div>
                  </div>
                  <span className={`badge ${info.healthy ? "ok" : "err"}`}>
                    {info.healthy ? "Connected" : "Unavailable"}
                  </span>
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
};
