export type Role = 'admin' | 'operator' | 'viewer';

export interface User {
  user_id: string;
  username: string;
  role: Role;
}

export interface AuthMeResponse {
  authenticated: boolean;
  needs_bootstrap: boolean;
  user: User | null;
  csrf_token?: string;
}

export interface RoutedState {
  routed: boolean;
  routed_slot: string | null;
  routed_digest: string | null;
  routed_config_version?: string | null;
  routed_schema_version?: number | null;
  external_url?: string | null;
  mutation_generation?: number;
  aws_status?: string;
}

export interface OverviewEnvRow {
  environment: string;
  display_label: string;
  target_type: string;
  disposable: boolean;
  requires_admin: boolean;
  generation: number;
  current_release_id: string | null;
  current_artifact_id: string | null;
  current_display_name: string | null;
  healthy_digest: string | null;
  current_config_version: string | null;
  current_schema_version: number | null;
  last_good_release_id: string | null;
  last_good_digest: string | null;
  latest_attempt_release_id: string | null;
  latest_attempt_status: string | null;
  latest_attempt_failed_gate: string | null;
  latest_attempt_recovery_verified: boolean | null;
  business_gate_status: string;
  routed_state: RoutedState;
  external_url: string | null;
}

export interface Artifact {
  artifact_id: string;
  display_name: string;
  image_digest: string;
  digest_source: string;
  image_tag_display: string | null;
  image_config_id: string | null;
  commit_sha: string | null;
  configuration_version: string;
  schema_version: number;
  compatible_schema_range: [number, number];
  fault_mode: string;
  notes: string;
  created_by: string;
  created_at: string;
}

export interface GateResult {
  gate: string;
  status: string;
  detail: string;
  duration_ms: number;
}

export interface ReleaseRecord {
  release_id: string;
  environment: string;
  action: string;
  idempotency_key: string | null;
  requested_by: string;
  artifact_id: string;
  target_digest: string;
  target_config_version: string;
  target_schema_version: number;
  previous_release_id: string | null;
  previous_digest: string | null;
  previous_config_version: string | null;
  previous_schema_version: number | null;
  expected_generation: number | null;
  status: string;
  failed_gate: string | null;
  failure_reason: string | null;
  routed_digest: string | null;
  routed_slot: string | null;
  recovery_target_release_id: string | null;
  recovery_verified: boolean;
  rollback_reason: string | null;
  pre_existing_record_id: string | null;
  smoke_record_id: string | null;
  timings: Record<string, number>;
  gates: GateResult[];
  logs: Array<{ ts: string; message: string }>;
  started_at: string;
  finished_at: string | null;
}

export interface ReleaseEvent {
  event_id: string;
  seq: number;
  from_status: string | null;
  to_status: string;
  gate_name: string | null;
  outcome: string | null;
  reason: string | null;
  routed_digest: string | null;
  created_at: string;
}

export interface DeployPreviewResponse {
  environment: OverviewEnvRow & { name: string };
  current: {
    release_id: string | null;
    artifact_id: string | null;
    display_name?: string | null;
    image_digest: string | null;
    configuration_version: string | null;
    schema_version: number | null;
    routed_digest: string | null;
    routed_slot: string | null;
  };
  proposed: {
    artifact_id: string;
    display_name: string;
    image_digest: string;
    image_tag_display: string | null;
    configuration_version: string;
    schema_version: number;
    compatible_schema_range: [number, number];
    fault_mode: string;
  };
  last_good: {
    release_id: string | null;
    artifact_id: string | null;
    image_digest: string | null;
    configuration_version: string | null;
    schema_version: number | null;
  };
  schema_compatible: boolean;
  schema_compatibility_reason: string;
  live_database_schema_version: number;
  expected_generation: number;
  gates_planned: string[];
}
