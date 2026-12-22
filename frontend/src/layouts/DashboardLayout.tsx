import React from "react";
import {
  Activity,
  BookOpen,
  Briefcase,
  Clock,
  FileSearch,
  FileText,
  MessageSquare,
  Share2,
  Shield,
  Upload,
} from "lucide-react";
import { HealthResponse, NavSection } from "../types/health";

interface DashboardLayoutProps {
  activeSection: NavSection;
  onSelectSection: (section: NavSection) => void;
  health: HealthResponse | null;
  healthError: string | null;
  children: React.ReactNode;
}

const NAV_ITEMS: { id: NavSection; label: string; icon: React.ReactNode }[] = [
  { id: "dashboard", label: "Dashboard", icon: <Activity size={18} /> },
  { id: "cases", label: "Cases", icon: <Briefcase size={18} /> },
  { id: "import", label: "Evidence Import", icon: <Upload size={18} /> },
  { id: "explorer", label: "Evidence Explorer", icon: <FileSearch size={18} /> },
  { id: "investigation", label: "AI Investigation", icon: <MessageSquare size={18} /> },
  { id: "terminology", label: "Terminology", icon: <BookOpen size={18} /> },
  { id: "graph", label: "Relationship Graph", icon: <Share2 size={18} /> },
  { id: "timeline", label: "Timeline", icon: <Clock size={18} /> },
  { id: "findings", label: "Findings & Reports", icon: <FileText size={18} /> },
];

export const DashboardLayout: React.FC<DashboardLayoutProps> = ({
  activeSection,
  onSelectSection,
  health,
  healthError,
  children,
}) => {
  const statusClass = healthError
    ? "unhealthy"
    : health?.status === "healthy"
      ? "healthy"
      : health?.status === "degraded"
        ? "degraded"
        : "unhealthy";

  const statusLabel = healthError
    ? "Backend Offline"
    : health
      ? `System ${health.status.toUpperCase()}`
      : "Checking...";

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <Shield size={24} color="#38bdf8" />
          <div>
            <div className="brand-title">Forensics AI</div>
            <div className="brand-sub">Local Investigation Suite</div>
          </div>
        </div>
        <nav className="nav-list">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`nav-item ${activeSection === item.id ? "active" : ""}`}
              onClick={() => onSelectSection(item.id)}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          ))}
        </nav>
      </aside>
      <div className="main-area">
        <header className="topbar">
          <div>
            <strong>Local Digital Forensics Platform</strong>
            {health && (
              <span style={{ color: "var(--text-secondary)", marginLeft: "0.75rem", fontSize: "0.82rem" }}>
                v{health.version} ({health.environment})
              </span>
            )}
          </div>
          <div className="status-pill">
            <span className={`dot ${statusClass}`} />
            <span>{statusLabel}</span>
          </div>
        </header>
        <main className="content">{children}</main>
      </div>
    </div>
  );
};
