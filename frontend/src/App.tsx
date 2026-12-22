import { useCallback, useEffect, useState } from "react";
import { fetchHealth } from "./api/client";
import { DashboardLayout } from "./layouts/DashboardLayout";
import { CasesPage } from "./pages/CasesPage";
import { DashboardPage } from "./pages/DashboardPage";
import { ExplorerPage } from "./pages/ExplorerPage";
import { FindingsPage } from "./pages/FindingsPage";
import { GraphPage } from "./pages/GraphPage";
import { ImportPage } from "./pages/ImportPage";
import { InvestigationPage } from "./pages/InvestigationPage";
import { TerminologyPage } from "./pages/TerminologyPage";
import { TimelinePage } from "./pages/TimelinePage";
import { HealthResponse, NavSection } from "./types/health";

export function App() {
  const [activeSection, setActiveSection] = useState<NavSection>("dashboard");
  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);

  const loadHealth = useCallback(async () => {
    try {
      const data = await fetchHealth();
      setHealth(data);
      setHealthError(null);
    } catch (err) {
      setHealthError(err instanceof Error ? err.message : "Unknown error");
    }
  }, []);

  useEffect(() => {
    void loadHealth();
  }, [loadHealth]);

  return (
    <DashboardLayout
      activeSection={activeSection}
      onSelectSection={setActiveSection}
      health={health}
      healthError={healthError}
    >
      {activeSection === "dashboard" && (
        <DashboardPage health={health} healthError={healthError} onRefresh={loadHealth} />
      )}
      {activeSection === "cases" && (
        <CasesPage selectedCaseId={selectedCaseId} onSelectCase={setSelectedCaseId} />
      )}
      {activeSection === "import" && <ImportPage selectedCaseId={selectedCaseId} />}
      {activeSection === "explorer" && <ExplorerPage selectedCaseId={selectedCaseId} />}
      {activeSection === "investigation" && <InvestigationPage selectedCaseId={selectedCaseId} />}
      {activeSection === "terminology" && <TerminologyPage selectedCaseId={selectedCaseId} />}
      {activeSection === "graph" && <GraphPage selectedCaseId={selectedCaseId} />}
      {activeSection === "timeline" && <TimelinePage selectedCaseId={selectedCaseId} />}
      {activeSection === "findings" && <FindingsPage selectedCaseId={selectedCaseId} />}
    </DashboardLayout>
  );
}

export default App;
