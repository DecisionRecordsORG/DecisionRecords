// v1.5 Role types
export type GlobalRole = 'user' | 'provisional_admin' | 'steward' | 'admin';

export interface TenantMembership {
  id: number;
  user_id: number;
  tenant_id: number;
  global_role: GlobalRole;
  joined_at: string;
}

// v1.5 Tenant info (included in /api/user/me response)
export type MaturityState = 'bootstrap' | 'mature';

export interface TenantInfo {
  id: number;
  domain: string;
  name: string | null;
  maturity_state: MaturityState;
  admin_count: number;
  steward_count: number;
  team_profile_answered?: boolean;  // True once the team profile questions have an answer
}

export interface User {
  id: number;
  email: string;
  name: string;  // Full name (computed from first_name + last_name)
  first_name?: string;
  last_name?: string;
  sso_domain: string;
  auth_type: 'sso' | 'webauthn' | 'local' | 'oidc';
  is_admin: boolean;  // Legacy field - use membership.global_role for v1.5
  has_passkey: boolean;
  has_password: boolean;
  email_verified: boolean;
  has_seen_admin_onboarding: boolean;
  created_at: string;
  last_login: string;
  // v1.5 additions
  membership?: TenantMembership;
  global_role?: GlobalRole;  // Convenience field populated by backend
  tenant_info?: TenantInfo;  // Tenant status info for governance UI
  // GDPR fields
  deletion_requested_at?: string;
  deletion_scheduled_at?: string;
}

export interface MasterAccount {
  id: number;
  username: string;
  name: string;
  created_at: string;
  last_login: string;
}

export interface ITInfrastructure {
  id: number;
  name: string;
  type: InfrastructureType;
  description: string | null;
  domain: string;
  created_at: string;
  updated_at: string;
  created_by: User | null;
}

export type InfrastructureType = 'application' | 'network' | 'database' | 'server' | 'service' | 'api' | 'storage' | 'cloud' | 'container' | 'other';

// v1.5 Space types
export type VisibilityPolicy = 'tenant_visible' | 'space_focused';

export interface Space {
  id: number;
  tenant_id: number;
  name: string;
  description: string | null;
  is_default: boolean;
  visibility_policy: VisibilityPolicy;
  created_by_id: number | null;
  created_at: string;
  decision_count?: number;  // Optional, included in GET /api/spaces/:id
}

/** A space as GET /api/decisions names it on each decision. */
export type SpaceSummary = Pick<Space, 'id' | 'name' | 'is_default'>;

export interface DecisionSpace {
  id: number;
  decision_id: number;
  space_id: number;
  added_at: string;
  added_by_id: number | null;
}

/** A member of the caller's tenant, as returned by GET /api/tenant/members. */
export interface TenantMember {
  id: number;
  name: string;
}

export interface DecisionReference {
  id: number;
  display_id?: string;
  decision_number?: number;
  title: string;
  status: DecisionStatus;
}

export interface DecisionRelationship {
  id: number;
  direction: 'outgoing' | 'incoming';
  relationship_type: string;
  label: string;
  inverse_label?: string;
  description?: string;
  notes?: string | null;
  has_status_effect?: boolean;
  counterpart: DecisionReference | null;
  created_at?: string;
  updated_at?: string;
}

export interface DecisionRelationshipType {
  key: string;
  label: string;
  inverse_label: string;
  description: string;
  builtin: boolean;
  directional: boolean;
  has_status_effect: boolean;
  pack_ids: string[];
}

export interface DecisionRelationshipPack {
  id: string;
  label: string;
  description: string;
  relationship_types: string[];
  default_selected?: boolean;
}

export interface DecisionRelationshipCatalog {
  packs: DecisionRelationshipPack[];
  types: DecisionRelationshipType[];
  default_selected_pack_ids?: string[];
}

export interface CustomDecisionRelationshipType {
  key: string;
  label: string;
  inverse_label: string;
  description: string;
}

export interface DecisionRelationshipSettings {
  selected_pack_ids: string[];
  enabled_relationship_types: string[];
  custom_relationship_types: CustomDecisionRelationshipType[];
}

export interface DecisionRelationshipSettingsResponse {
  message?: string;
  config: DecisionRelationshipSettings;
  effective_catalog: DecisionRelationshipCatalog;
  available_catalog: DecisionRelationshipCatalog;
}

export interface Decision {
  id: number;
  display_id?: string;  // e.g., "GYH-034"
  decision_number?: number;
  title: string;
  context: string;
  decision: string;
  status: DecisionStatus;
  consequences: string;
  // Optional type from the tenant's decision template; kept as stored when the template changes
  decision_type?: string | null;
  created_at: string;
  updated_at: string;
  domain?: string;
  created_by?: User;
  updated_by?: User;
  deleted_at?: string;
  deleted_by?: User;
  history?: DecisionHistory[];
  infrastructure?: ITInfrastructure[];
  // v1.5 additions
  tenant_id?: number;
  // The list (GET /api/decisions) gives each space as {id, name, is_default};
  // the single decision (GET /api/decisions/<id>) gives the full Space record
  spaces?: SpaceSummary[];
  // Decision owner (person who made the decision, may differ from who logged it)
  owner_id?: number;
  owner_email?: string;
  owner?: User;
  outgoing_relationships?: DecisionRelationship[];
  incoming_relationships?: DecisionRelationship[];
  // What the signed-in user may do with the status and the text (GET /api/decisions/<id> and the write routes)
  status_rules?: StatusRules;
  // Comments that have not been deleted: the count on the list, the comments themselves on the
  // single decision (GET /api/decisions/<id>), oldest first
  comment_count?: number;
  comments?: DecisionComment[];
}

/** Where a comment was written; null for comments older than the field. */
export type CommentChannel = 'web' | 'slack' | 'teams' | 'mcp' | 'api' | 'system';

/** A comment on a decision, as GET/POST /api/decisions/<id>/comments return it. */
export interface DecisionComment {
  id: number;
  decision_id: number;
  // Stored escaped, as decision text is: shown through decodeEntities, never as HTML
  body: string;
  // The author's name (never an email address)
  author: string;
  user_id: number | null;
  channel: CommentChannel | null;
  created_at: string;
  // Whether the signed-in person may delete it: its author, or an admin or steward
  can_delete?: boolean;
}

/** A decision whose supersedes link points at this one. */
export interface SupersedingDecisionRef {
  id: number;
  display_id: string;
  title: string;
  relationship_id: number;
}

export type StatusChangeAuthority = 'members' | 'owner_and_stewards' | 'stewards';
export type AcceptedTextPolicy = 'editable' | 'locked';

/** The organisation's decision rules (Organisation settings > Governance). */
export interface GovernanceSettings {
  status_change_authority: StatusChangeAuthority;
  status_change_note_required: boolean;
  accepted_text_policy: AcceptedTextPolicy;
}

export interface GovernanceResponse {
  settings: GovernanceSettings;
  defaults: GovernanceSettings;
  options: {
    status_change_authority: StatusChangeAuthority[];
    status_change_note_required: boolean[];
    accepted_text_policy: AcceptedTextPolicy[];
  };
  changed?: string[];
  message?: string;
}

/** What the signed-in user may do with a decision's status and text. */
export interface StatusRules {
  status: DecisionStatus;
  can_change_status: boolean;
  allowed_statuses: DecisionStatus[];
  cannot_change_status_reason: string | null;
  note_required: boolean;
  note_max_length: number;
  text_locked: boolean;
  text_locked_reason: string | null;
  superseded_by: SupersedingDecisionRef[];
  superseded_without_link: boolean;
  can_undo_supersede: boolean;
  /**
   * Whether a decision that supersedes this one may be recorded by this user: false without
   * authority, or when another decision already supersedes it. Offer "Replace with a new
   * decision" only then.
   */
  can_supersede?: boolean;
  /** Why not, in words (null when can_supersede is true). */
  cannot_supersede_reason?: string | null;
  /** False when the organisation's setting lets only some people change the owner and this user is not one of them. */
  can_change_owner?: boolean;
  cannot_change_owner_reason?: string | null;
  settings: GovernanceSettings;
}

/** GET /api/decisions/creation-rules: the statuses this user may create a decision with. */
export interface CreationRules {
  allowed_statuses: DecisionStatus[];
  default_status: DecisionStatus;
  /** Why a status is not allowed, by status (only the refused ones). */
  cannot_create_reasons: Partial<Record<DecisionStatus, string>>;
  /** False when only admins and stewards may name the owner of a new decision (the owner fields are disabled). */
  can_set_owner?: boolean;
  cannot_set_owner_reason?: string | null;
  settings: GovernanceSettings;
}

/** Response of POST /api/decisions/<id>/status. */
export interface StatusChangeResponse {
  message: string;
  changed: boolean;
  previous_status: DecisionStatus;
  decision: Decision;
}

/** Response of POST /api/decisions/<id>/undo-supersede. */
export interface UndoSupersedeResponse {
  message: string;
  previous_status: DecisionStatus;
  restored_status: DecisionStatus;
  removed_links: { id: number; display_id: string }[];
  decision: Decision;
}

/** A refusal by the decision rules: {error, code, ...details}. Older errors have no code. */
export interface DecisionRefusal {
  error: string;
  code?: string;
  existing_id?: number;
  existing_display_id?: string;
  allowed?: DecisionStatus[];
  fields?: string[];
  /** On a 403 not_permitted: what was refused, e.g. 'change_owner'. */
  action?: string;
}

export type HistoryEventType =
  | 'created' | 'edited' | 'status_changed' | 'superseded' | 'supersede_undone'
  | 'relationship_changed' | 'deleted' | 'restored';

export type HistoryChannel = 'web' | 'slack' | 'teams' | 'mcp' | 'api' | 'system';

export interface DecisionHistory {
  id: number;
  decision_id: number;
  title: string;
  context: string;
  decision: string;
  status: DecisionStatus;
  consequences: string;
  decision_type?: string | null;
  changed_at: string;
  changed_by?: User | null;
  change_reason?: string | null;
  // The event (stored since 2.10.0; worked out from the next entry for older ones)
  event_type?: HistoryEventType | null;
  previous_status?: DecisionStatus | null;
  new_status?: DecisionStatus | null;
  changed_fields?: string[] | null;
  channel?: HistoryChannel | null;
  client?: { kind: string; id: number | string; name: string | null } | null;
  related_decision?: { id: number; display_id: string | null } | null;
  derived?: boolean;
  details_recorded?: boolean;
  superseded_without_link?: boolean;
}

export type DecisionStatus = 'proposed' | 'accepted' | 'archived' | 'superseded';

export interface SSOConfig {
  id: number;
  domain: string;
  provider_name: string;
  client_id: string;
  discovery_url: string;
  enabled: boolean;
  created_at: string;
}

export interface EmailConfig {
  id: number;
  domain: string;
  smtp_server: string;
  smtp_port: number;
  smtp_username: string;
  from_email: string;
  from_name: string;
  use_tls: boolean;
  enabled: boolean;
}

/** Which spaces a person gets decision emails about. */
export type SpaceScope = 'all' | 'selected';

export interface Subscription {
  notify_on_create: boolean;
  notify_on_update: boolean;
  notify_on_status_change: boolean;
  /** 'all' (the default) or 'selected': only decisions in space_ids. */
  space_scope?: SpaceScope;
  /** The chosen spaces that still exist; empty with 'all'. */
  space_ids?: number[];
  /** 'selected', and every chosen space has been deleted: no decision emails. */
  spaces_no_longer_exist?: boolean;
}

export interface ApiError {
  error: string;
}

export interface AuthConfig {
  domain: string;
  auth_method: 'sso' | 'webauthn' | 'slack_oidc' | string;
  allow_registration: boolean;
  require_approval: boolean;
  rp_name: string;
  tenant_prefix?: string;  // 3-letter prefix for decision IDs
  allow_password?: boolean;
  allow_passkey?: boolean;
  allow_slack_oidc?: boolean;  // Allow "Sign in with Slack" option
  allow_google_oauth?: boolean;  // Allow "Sign in with Google" option
  allow_microsoft_oauth?: boolean;  // Allow "Sign in with Microsoft" option
  id?: number;
  created_at?: string;
  updated_at?: string;
}

export interface WebAuthnCredential {
  id: number;
  credential_id: string;
  device_name: string;
  created_at: string;
  last_used_at: string | null;
}

export interface WebAuthnRegistrationOptions {
  rp: {
    name: string;
    id: string;
  };
  user: {
    id: string;
    name: string;
    displayName: string;
  };
  challenge: string;
  pubKeyCredParams: Array<{
    type: string;
    alg: number;
  }>;
  timeout?: number;
  excludeCredentials?: Array<{
    type: string;
    id: string;
    transports?: string[];
  }>;
  authenticatorSelection?: {
    residentKey?: string;
    userVerification?: string;
    authenticatorAttachment?: string;
  };
  attestation?: string;
}

export interface WebAuthnAuthenticationOptions {
  challenge: string;
  timeout?: number;
  rpId: string;
  allowCredentials?: Array<{
    type: string;
    id: string;
    transports?: string[];
  }>;
  userVerification?: string;
}

export interface AccessRequest {
  id: number;
  email: string;
  name: string;
  domain: string;
  reason: string | null;
  status: 'pending' | 'approved' | 'rejected';
  created_at: string;
  updated_at: string;
  processed_by: User | null;
  processed_at: string | null;
  rejection_reason: string | null;
}

export interface TenantStatus {
  domain: string;
  has_users: boolean;
  user_count: number;
  auth_method: 'sso' | 'webauthn';
  allow_registration: boolean;
  require_approval: boolean;  // Tenant's configured setting (admin's choice)
  effective_require_approval: boolean;  // Actual behavior (accounts for tenant capability)
  can_process_access_requests: boolean;  // Whether tenant has admins who can approve
  has_sso: boolean;
  sso_provider: string | null;
  sso_id: number | null;
  email_verification_required: boolean;
}

export interface EmailVerificationResponse {
  message: string;
  email: string;
  purpose: 'signup' | 'access_request' | 'login';
  token?: string;  // Only in debug mode
}

export interface VerificationStatus {
  valid: boolean;
  email?: string;
  domain?: string;
  purpose?: 'signup' | 'access_request' | 'login';
  expired?: boolean;
  verified?: boolean;
  error?: string;
}

export interface RoleRequest {
  id: number;
  user_id: number;
  tenant_id: number;
  requested_role: GlobalRole;
  reason: string | null;
  status: 'pending' | 'approved' | 'rejected';
  created_at: string;
  reviewed_at: string | null;
  reviewed_by?: User;
  user?: User;
}
