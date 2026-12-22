import React, { useCallback, useEffect, useState } from "react";
import {
  fetchCaseExtractions,
  fetchExtractionInventory,
  processExtraction,
  uploadExtraction,
} from "../api/client";
import { ExtractionItem, InventoryBreakdown } from "../types/forensics";

interface ImportPageProps {
  selectedCaseId: string | null;
}

export const ImportPage: React.FC<ImportPageProps> = ({ selectedCaseId }) => {
  const [extractionName, setExtractionName] = useState("");
  const [files, setFiles] = useState<FileList | null>(null);
  const [extractions, setExtractions] = useState<ExtractionItem[]>([]);
  const [inventory, setInventory] = useState<InventoryBreakdown | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadExtractions = useCallback(async () => {
    if (!selectedCaseId) return;
    try {
      const list = await fetchCaseExtractions(selectedCaseId);
      setExtractions(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load extractions");
    }
  }, [selectedCaseId]);

  useEffect(() => {
    void loadExtractions();
  }, [loadExtractions]);

  if (!selectedCaseId) {
    return (
      <div className="card">
        <h2 className="section-title">Evidence Import</h2>
        <p style={{ color: "var(--text-secondary)" }}>
          Select or create a case in the <strong>Cases</strong> tab first.
        </p>
      </div>
    );
  }

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!files || files.length === 0 || !extractionName.trim()) return;
    setError(null);
    setStatusMsg("Uploading & computing SHA-256 hashes...");
    try {
      const { extraction } = await uploadExtraction(
        selectedCaseId,
        extractionName.trim(),
        files
      );
      setStatusMsg(`Uploaded ${extraction.extraction_name}. Processing export...`);
      await processExtraction(extraction.id);
      setStatusMsg("Extraction processed successfully.");
      setExtractionName("");
      await loadExtractions();
      const inv = await fetchExtractionInventory(extraction.id);
      setInventory(inv);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import failed");
      setStatusMsg(null);
    }
  };

  const handleViewInventory = async (extractionId: string) => {
    try {
      const inv = await fetchExtractionInventory(extractionId);
      setInventory(inv);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load inventory");
    }
  };

  return (
    <div style={{ display: "grid", gap: "1.5rem" }}>
      <div className="card">
        <h2 className="section-title">Upload Forensic Extraction</h2>
        {error && <p style={{ color: "var(--danger)", marginBottom: "0.75rem" }}>{error}</p>}
        {statusMsg && <p style={{ color: "var(--accent)", marginBottom: "0.75rem" }}>{statusMsg}</p>}
        <form onSubmit={handleUpload} style={{ display: "grid", gap: "0.75rem", maxWidth: 520 }}>
          <input
            placeholder="Extraction Name (e.g., Pixel8_XAMN_Export)"
            value={extractionName}
            onChange={(e) => setExtractionName(e.target.value)}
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
            type="file"
            multiple
            onChange={(e) => setFiles(e.target.files)}
            required
          />
          <button
            type="submit"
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
            Upload & Process
          </button>
        </form>
      </div>

      <div className="card">
        <h2 className="section-title">Case Extractions ({extractions.length})</h2>
        <div style={{ display: "grid", gap: "0.75rem" }}>
          {extractions.map((ext) => (
            <div
              key={ext.id}
              style={{
                padding: "0.9rem",
                borderRadius: "0.55rem",
                border: "1px solid var(--border-color)",
                background: "var(--bg-secondary)",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
              }}
            >
              <div>
                <div style={{ fontWeight: 600 }}>{ext.extraction_name}</div>
                <div style={{ fontSize: "0.8rem", color: "var(--text-secondary)" }}>
                  Format: {ext.source_format} | Adapter: {ext.parser_adapter || "pending"} (
                  {ext.parser_version || "-"})
                </div>
              </div>
              <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                <span className="badge ok">{ext.status}</span>
                <button
                  type="button"
                  onClick={() => handleViewInventory(ext.id)}
                  style={{
                    padding: "0.35rem 0.7rem",
                    borderRadius: "0.4rem",
                    border: "1px solid var(--border-color)",
                    background: "var(--bg-card)",
                    color: "var(--text-primary)",
                    cursor: "pointer",
                    fontSize: "0.8rem",
                  }}
                >
                  Inventory
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      {inventory && (
        <div className="card">
          <h2 className="section-title">Artefact Inventory</h2>
          <p style={{ fontSize: "0.85rem", color: "var(--text-secondary)", marginBottom: "0.75rem" }}>
            Files: {inventory.total_files} | Records: {inventory.total_records} | Unsupported:{" "}
            {inventory.unsupported_records.length} | Failed: {inventory.failed_records.length}
          </p>
          <div className="dep-grid">
            {Object.entries(inventory.type_counts).map(([type, count]) => (
              <div key={type} className="dep-card">
                <span style={{ textTransform: "capitalize" }}>{type}</span>
                <strong>{count}</strong>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
