import React, { useCallback, useEffect, useState } from "react";
import {
  fetchCalls,
  fetchContacts,
  fetchConversationDetail,
  fetchConversations,
  fetchEvidenceRecords,
} from "../api/client";
import {
  CallLogItem,
  ContactItem,
  ConversationDetail,
  ConversationItem,
  EvidenceRecordItem,
} from "../types/forensics";

interface ExplorerPageProps {
  selectedCaseId: string | null;
}

type ExplorerTab = "conversations" | "contacts" | "calls" | "records";

export const ExplorerPage: React.FC<ExplorerPageProps> = ({ selectedCaseId }) => {
  const [tab, setTab] = useState<ExplorerTab>("conversations");
  const [query, setQuery] = useState("");
  const [conversations, setConversations] = useState<ConversationItem[]>([]);
  const [activeConv, setActiveConv] = useState<ConversationDetail | null>(null);
  const [contacts, setContacts] = useState<ContactItem[]>([]);
  const [calls, setCalls] = useState<CallLogItem[]>([]);
  const [records, setRecords] = useState<EvidenceRecordItem[]>([]);
  const [selectedRecord, setSelectedRecord] = useState<EvidenceRecordItem | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    if (!selectedCaseId) return;
    setError(null);
    try {
      const [convs, cnts, cls, recs] = await Promise.all([
        fetchConversations(selectedCaseId, query || undefined),
        fetchContacts(selectedCaseId, query || undefined),
        fetchCalls(selectedCaseId, query || undefined),
        fetchEvidenceRecords(selectedCaseId, query || undefined),
      ]);
      setConversations(convs);
      setContacts(cnts);
      setCalls(cls);
      setRecords(recs);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load evidence");
    }
  }, [selectedCaseId, query]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  if (!selectedCaseId) {
    return (
      <div className="card">
        <h2 className="section-title">Evidence Explorer</h2>
        <p style={{ color: "var(--text-secondary)" }}>
          Select or create a case in the <strong>Cases</strong> tab to browse evidence.
        </p>
      </div>
    );
  }

  const openConversation = async (id: string) => {
    try {
      const detail = await fetchConversationDetail(id);
      setActiveConv(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load conversation");
    }
  };

  return (
    <div style={{ display: "grid", gap: "1.25rem" }}>
      <div className="card" style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap", alignItems: "center" }}>
        <input
          placeholder="Exact keyword, phone number, or source ID search..."
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          style={{
            flex: 1,
            minWidth: 240,
            padding: "0.55rem 0.75rem",
            borderRadius: "0.45rem",
            border: "1px solid var(--border-color)",
            background: "var(--bg-secondary)",
            color: "var(--text-primary)",
          }}
        />
        {(["conversations", "contacts", "calls", "records"] as ExplorerTab[]).map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => setTab(t)}
            className={`nav-item ${tab === t ? "active" : ""}`}
            style={{ border: "1px solid var(--border-color)", textTransform: "capitalize" }}
          >
            {t}
          </button>
        ))}
      </div>

      {error && <p style={{ color: "var(--danger)" }}>{error}</p>}

      {tab === "conversations" && (
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1.5fr", gap: "1rem" }}>
          <div className="card">
            <h2 className="section-title">Conversations ({conversations.length})</h2>
            <div style={{ display: "grid", gap: "0.5rem" }}>
              {conversations.map((c) => (
                <div
                  key={c.id}
                  onClick={() => openConversation(c.id)}
                  style={{
                    padding: "0.75rem",
                    borderRadius: "0.5rem",
                    border: activeConv?.id === c.id ? "1px solid var(--accent)" : "1px solid var(--border-color)",
                    background: "var(--bg-secondary)",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ fontWeight: 600 }}>{c.title || c.source_conversation_id}</div>
                  <div style={{ fontSize: "0.78rem", color: "var(--text-secondary)" }}>
                    {c.message_count} messages | {c.participants_json.join(", ")}
                  </div>
                </div>
              ))}
            </div>
          </div>
          <div className="card">
            <h2 className="section-title">Thread Messages</h2>
            {!activeConv ? (
              <p style={{ color: "var(--text-secondary)" }}>Select a conversation to view ordered messages.</p>
            ) : (
              <div style={{ display: "grid", gap: "0.65rem" }}>
                {activeConv.messages.map((m) => (
                  <div
                    key={m.id}
                    style={{
                      padding: "0.75rem",
                      borderRadius: "0.5rem",
                      background: "var(--bg-secondary)",
                      border: "1px solid var(--border-color)",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.75rem", color: "var(--text-secondary)" }}>
                      <span>
                        <strong>{m.sender}</strong> → {m.recipient}
                      </span>
                      <span>
                        {m.sent_at_raw || m.sent_at_utc} | Ref: {m.original_source_record_id}
                      </span>
                    </div>
                    <div style={{ marginTop: "0.35rem", fontSize: "0.9rem" }}>{m.body}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {tab === "contacts" && (
        <div className="card">
          <h2 className="section-title">Contacts ({contacts.length})</h2>
          <div className="dep-grid">
            {contacts.map((c) => (
              <div key={c.id} className="dep-card" style={{ display: "block" }}>
                <div style={{ fontWeight: 600 }}>{c.display_name || "Unnamed Contact"}</div>
                <div style={{ fontSize: "0.8rem", color: "var(--text-secondary)", marginTop: "0.25rem" }}>
                  Phones: {c.phone_numbers.map((p) => p.normalized_number).join(", ") || "-"}
                </div>
                <div style={{ fontSize: "0.75rem", color: "var(--text-secondary)" }}>
                  Ref: {c.original_source_record_id}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === "calls" && (
        <div className="card">
          <h2 className="section-title">Call Logs ({calls.length})</h2>
          <div style={{ display: "grid", gap: "0.5rem" }}>
            {calls.map((c) => (
              <div key={c.id} className="dep-card">
                <div>
                  <strong>{c.direction.toUpperCase()}</strong>: {c.caller} → {c.callee}
                  <div style={{ fontSize: "0.78rem", color: "var(--text-secondary)" }}>
                    {c.call_time_raw} | Duration: {c.duration_seconds ?? 0}s | Ref: {c.original_source_record_id}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === "records" && (
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1rem" }}>
          <div className="card">
            <h2 className="section-title">All Evidence Records ({records.length})</h2>
            <div style={{ display: "grid", gap: "0.5rem", maxHeight: 480, overflowY: "auto" }}>
              {records.map((r) => (
                <div
                  key={r.id}
                  onClick={() => setSelectedRecord(r)}
                  style={{
                    padding: "0.7rem",
                    borderRadius: "0.45rem",
                    border: selectedRecord?.id === r.id ? "1px solid var(--accent)" : "1px solid var(--border-color)",
                    background: "var(--bg-secondary)",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ fontWeight: 600 }}>
                    [{r.evidence_type}] {r.original_source_record_id}
                  </div>
                  <div style={{ fontSize: "0.78rem", color: "var(--text-secondary)" }}>
                    {r.source_application || "Unknown"} | {r.processing_status}
                  </div>
                </div>
              ))}
            </div>
          </div>
          <div className="card">
            <h2 className="section-title">Original Source Provenance</h2>
            {!selectedRecord ? (
              <p style={{ color: "var(--text-secondary)" }}>Click any record to inspect its provenance and raw metadata.</p>
            ) : (
              <pre style={{ fontSize: "0.78rem", overflowX: "auto", color: "var(--text-secondary)" }}>
                {JSON.stringify(selectedRecord, null, 2)}
              </pre>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
