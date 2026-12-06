export type Role = "super_admin" | "org_admin" | "quality_manager" | "reviewer" | "agent";
export type Label = "compliant" | "needs_review" | "violation";

export interface Me {
  id: string;
  email: string;
  name: string;
  role: Role;
  org: { id: string; name: string; slug: string } | null;
  permissions: string[];
}

export interface Message {
  id: string;
  seq: number;
  speaker_role: "customer" | "agent" | "system";
  speaker_name: string | null;
  ts: string | null;
  text: string;
}

export interface Conversation {
  id: string;
  external_id: string | null;
  channel: "phone" | "email" | "chat";
  subject: string | null;
  agent_name: string | null;
  agent_user_id: string | null;
  source_format: string;
  started_at: string | null;
  created_at: string;
  message_count: number;
  messages?: Message[];
  latest_evaluation?: { id: string; overall_score: number; compliance_label: Label; passed: boolean } | null;
  evaluations?: { id: string; purpose: string; config_name: string; overall_score: number; compliance_label: Label; created_at: string }[];
}

export interface Citation {
  chunk_id: string;
  document_id: string;
  title: string;
  quote: string;
}

export interface CriterionScore {
  id: string;
  criterion_key: string;
  name: string;
  weight: number;
  mandatory: boolean;
  score: number;
  /** The model's score before the compliance cap; null on evaluations created before it was stored. */
  model_score: number | null;
  passed: boolean;
  explanation: string;
  evidence_status: "supported" | "insufficient";
  message_ids: string[];
  citations: Citation[];
}

export interface Claim {
  id: string;
  text: string;
  verdict: "verified" | "unsupported" | "contradicted" | "insufficient_evidence";
  explanation: string;
  message_ids: string[];
  citations: Citation[];
}

export interface Finding {
  id: string;
  policy_ref: string;
  title: string;
  description: string;
  severity: "low" | "medium" | "high";
  confidence: number;
  evidence_status: "supported" | "insufficient";
  message_ids: string[];
  citations: Citation[];
}

export interface Review {
  id: string;
  decision: string;
  feedback: string | null;
  human_overall_score: number;
  human_passed: boolean;
  human_label: Label;
  created_at: string;
  overrides: { criterion_score_id: string; criterion_key: string; score: number; comment: string | null }[];
  item_decisions: { item_type: string; item_id: string; decision: string; comment: string | null }[];
}

export interface Evaluation {
  id: string;
  job_id: string;
  conversation_id: string;
  purpose: string;
  config: {
    name: string;
    hash: string;
    model: { provider: string; model_id: string; key: string };
    prompt: { name: string; version: number; hash: string };
    criteria_version: number;
    pass_threshold: number;
  };
  overall_score: number;
  passed: boolean;
  compliance_label: Label;
  complaint_category: string | null;
  summary: string | null;
  injection_flag: boolean;
  validation_warnings: string[];
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  latency_ms: number;
  criterion_scores: CriterionScore[];
  claims: Claim[];
  findings: Finding[];
  review: Review | null;
  conversation: Conversation;
}

export interface Job {
  id: string;
  purpose: string;
  status: string;
  conversation_id: string;
  config_name: string;
  model_id: string;
  attempts: number;
  max_attempts: number;
  last_error: string | null;
  error_kind: string | null;
  created_at: string;
  finished_at: string | null;
  evaluation_id?: string | null;
}

export interface ModelConfig {
  id: string;
  name: string;
  config_hash: string;
  is_production: boolean;
  temperature: number;
  model?: { key: string; display_name: string; provider: string; model_id: string };
  prompt?: { name: string; version: number };
  criteria_version?: number;
}

export interface SideMetrics {
  items: number;
  failed_items: number;
  label_accuracy: number | null;
  violation_recall: number | null;
  violation_precision: number | null;
  violation_f1: number | null;
  flagged_recall: number | null;
  missed_violations: number;
  downgraded_violations: number;
  false_alarms: number;
  score_mae: number | null;
  finding_recall: number | null;
  human_agreement: number | null;
  total_cost_usd: number;
  cost_per_item_usd: number | null;
  total_tokens: number;
  latency_ms_mean: number | null;
  latency_ms_p95: number | null;
}

export interface ItemRef {
  item_id: string;
  conversation_id: string;
  expected: Label;
  predicted?: Label;
  score?: number;
  evaluation_id?: string;
}

export interface RegressionRun {
  id: string;
  status: string;
  dataset_revision_id: string;
  candidate_config_id: string;
  candidate_name: string;
  baseline_config_id: string;
  baseline_name: string;
  thresholds: Record<string, number>;
  metrics: { candidate?: SideMetrics; baseline?: SideMetrics };
  item_results: { candidate?: Record<string, ItemRef[]>; baseline?: Record<string, ItemRef[]> };
  gate_passed: boolean;
  gate_reasons: string[];
  is_simulated: boolean;
  created_at: string;
  completed_at: string | null;
  subjects?: Record<string, string>;
}
