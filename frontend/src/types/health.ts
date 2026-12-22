export interface DependencyHealth {
  healthy: boolean;
  detail?: string | null;
}

export interface HealthResponse {
  status: string;
  app_name: string;
  version: string;
  environment: string;
  llm_provider: string;
  llm_default_model: string;
  embedding_model: string;
  dependencies: Record<string, DependencyHealth>;
}

export type NavSection =
  | "dashboard"
  | "cases"
  | "import"
  | "explorer"
  | "investigation"
  | "terminology"
  | "graph"
  | "timeline"
  | "findings";
