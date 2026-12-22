export interface CaseItem {
  id: string;
  case_number: string;
  title: string;
  description: string | null;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ExtractionItem {
  id: string;
  case_id: string;
  device_id: string | null;
  extraction_name: string;
  source_format: string;
  parser_adapter: string | null;
  parser_version: string | null;
  status: string;
  manifest_path: string | null;
  summary_stats_json: Record<string, unknown>;
  created_at: string;
}

export interface InventoryBreakdown {
  extraction_id: string;
  case_id: string;
  status: string;
  source_format: string;
  parser_adapter: string | null;
  parser_version: string | null;
  total_files: number;
  corrupt_files: number;
  total_records: number;
  status_counts: Record<string, number>;
  type_counts: Record<string, number>;
  unsupported_records: Array<Record<string, unknown>>;
  failed_records: Array<Record<string, unknown>>;
}

export interface EvidenceRecordItem {
  id: string;
  case_id: string;
  extraction_id: string;
  source_application: string | null;
  original_source_record_id: string;
  original_file_reference: string | null;
  evidence_type: string;
  original_timestamp_raw: string | null;
  normalized_timestamp_utc: string | null;
  source_timezone: string | null;
  sha256_hash: string | null;
  parser_version: string;
  processing_status: string;
  raw_metadata_json: Record<string, unknown>;
}

export interface MessageItem {
  id: string;
  original_source_record_id: string;
  source_application: string | null;
  sender: string | null;
  recipient: string | null;
  body: string | null;
  sent_at_raw: string | null;
  sent_at_utc: string | null;
  attachments_json: string[];
}

export interface ConversationItem {
  id: string;
  source_conversation_id: string;
  source_application: string | null;
  title: string | null;
  participants_json: string[];
  message_count: number;
  started_at_utc: string | null;
  ended_at_utc: string | null;
}

export interface ConversationDetail extends ConversationItem {
  messages: MessageItem[];
}

export interface ContactItem {
  id: string;
  original_source_record_id: string;
  display_name: string | null;
  emails_json: string[];
  phone_numbers: { id: string; raw_number: string; normalized_number: string }[];
}

export interface CallLogItem {
  id: string;
  original_source_record_id: string;
  direction: string;
  caller: string | null;
  callee: string | null;
  duration_seconds: number | null;
  call_time_raw: string | null;
}

export interface FindingItem {
  id: string;
  case_id: string;
  investigation_question: string;
  neutral_observation: string;
  exact_source_references_json: string[];
  alternative_explanations_json: string[];
  limitations: string;
  model_name: string;
  agent_name: string;
  processing_run_id: string;
  confidence_indicator: string;
  validation_status: string;
  examiner_decision: string;
  examiner_notes: string | null;
}

export interface TerminologyItem {
  id: string;
  case_id: string;
  term: string;
  language: string | null;
  frequency: number;
  possible_meanings_json: string[];
  alternative_interpretations_json: string[];
  examiner_notes: string | null;
  review_status: string;
}

export interface GraphData {
  case_id: string;
  nodes: { id: string; type: string; label: string }[];
  edges: {
    id: string;
    source: string;
    target: string;
    relationship_type: string;
    explanation: string;
    method_used: string;
    confidence: string;
    is_explicit: boolean;
  }[];
}

export interface TimelineEventItem {
  id: string;
  event_type: string;
  timestamp_type: string;
  timestamp_raw: string | null;
  timestamp_utc: string | null;
  description: string;
  original_source_record_id: string;
}
