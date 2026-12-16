/** Shapes the API returns. Times are ISO-8601 UTC strings. */

export type Status = 'online' | 'degraded' | 'offline' | 'unknown'

export type Source = {
  ok: boolean
  stale: boolean
  last_success_at: string | null
  error: string | null
}

export type Capture = {
  interval_seconds: number
  sources: { host: Source; docker: Source }
}

export type Host = {
  /** The host's name in URLs: `local` is the host Vegapunk runs on. */
  key?: string | null
  /** The administrator's own name for the host, shown instead of `hostname` when set. */
  name?: string | null
  /** The conversation with the agent about this host, if one was started (by-key route only). */
  conversation_id?: string | null
  /** The server's clock; relative times are measured against it, not the browser's. */
  now: string
  hostname: string | null
  os: string | null
  kernel: string | null
  docker_version: string | null
  cpu_count: number | null
  boot_time: string | null
  latest: {
    observed_at: string
    cpu_pct: number | null
    mem_used: number
    mem_total: number
    disk_used: number
    disk_total: number
  } | null
  containers: { total: number; running: number; needs_attention: number }
  capture: Capture
}

/** The newest deeper readings of a host. Lists are empty where the host gives nothing. */
export type HostDetail = {
  /** Whether this Vegapunk was given the host's read-only mounts at all. */
  configured: boolean
  /** Whether there are recent readings to show. */
  available: boolean
  error: string | null
  observed_at: string | null
  cpu_model: string | null
  load: { '1': number; '5': number; '15': number } | null
  swap: { used: number; total: number } | null
  cores: { name: string; pct: number }[]
  filesystems: { mount: string; device: string | null; fstype: string | null; used: number; total: number }[]
  /** Bytes per second. A rate is null until there are two readings to compare. */
  disks: { name: string; disk_read: number | null; disk_write: number | null }[]
  interfaces: { name: string; net_rx: number | null; net_tx: number | null }[]
  /** °C, with the sensor's own high and critical limits when it reports them. */
  temperatures: { name: string; temp: number; temp_high: number | null; temp_crit: number | null }[]
}

export type HostSeriesMetric =
  | 'load1'
  | 'load5'
  | 'load15'
  | 'cpu_core'
  | 'swap_used'
  | 'swap_total'
  | 'fs_used'
  | 'fs_total'
  | 'fs_pct'
  | 'disk_read'
  | 'disk_write'
  | 'net_rx'
  | 'net_tx'
  | 'temp'

/** One metric's history, a series per instance (a core, a mount point, a disk, ...). */
export type HostSeries = {
  metric: string
  range: string
  resolution_seconds: number
  instances: { instance: string; points: { ts: string; value: number | null }[] }[]
}

export type HostMetrics = {
  range: string
  resolution_seconds: number
  points: {
    ts: string
    cpu_pct: number | null
    mem_pct: number | null
    disk_pct: number | null
  }[]
}

/** A GitHub repository linked in Settings, with what was last read about it. */
export type Repo = {
  id: number
  owner: string
  name: string
  url: string
  description: string | null
  default_branch: string | null
  private: boolean
  latest: { tag: string; name: string | null; published_at: string | null; url: string | null } | null
  checked_at: string | null
  /** Why the last check of it failed, if it did. */
  error: string | null
}

/** A repository as a container sees it: `running` is the image's tag, and `update` whether the
 * latest release is newer (`unknown` when either is not a version number). */
export type LinkedRepo = Repo & { running: string | null; update: 'available' | 'current' | 'unknown' }

/** A container's repository and how it was chosen. */
export type RepoLink = { mode: 'auto' | 'manual' | 'none'; repo: LinkedRepo | null }

/** The GitHub tab: the token's state (never the token) and the linked repositories. */
export type GitHubState = {
  token_saved: boolean
  token_hint: string | null
  /** The repositories the token can read, as GitHub last listed them; null if never listed. */
  available?: { owner: string; name: string; private: boolean }[] | null
  available_fetched_at?: string | null
  repos: (Repo & { containers: string[] })[]
}

export type ContainerItem = {
  id: string
  name: string
  image: string
  state: string
  health: string | null
  status: Status
  removed: boolean
  restart_count: number
  started_at: string | null
  cpu_pct: number | null
  mem_used: number | null
  mem_limit: number | null
  /** When an exited or dead container stopped; null while it runs, or when Docker didn't say. */
  stopped_at: string | null
  /** Its exit code while it is stopped; null while it runs. */
  exit_code: number | null
  /** The linked repository, in lists: enough to name it and flag a newer release. */
  repo?: { owner: string; name: string; url: string; update: LinkedRepo['update'] }
}

export type ContainerMetrics = {
  range: string
  resolution_seconds: number
  points: {
    ts: string
    cpu_pct: number | null
    mem_used: number | null
    mem_limit: number | null
    /** Bytes a second: network received and sent, disk read and written. Null where Docker
     * gives no counters (host networking has no network counters) and on the first sample. */
    net_rx: number | null
    net_tx: number | null
    disk_read: number | null
    disk_write: number | null
  }[]
}

export type ContainerDetail = ContainerItem & {
  /** The conversation with the agent about this container, if one was started. */
  conversation_id: string | null
  repo_link?: RepoLink
  now: string
  /** The last capture that listed it, for "last sync". */
  seen_at: string | null
  /** Restarts Vegapunk saw in the last 24 hours (`restart_count` is Docker's lifetime total). */
  restarts_24h: number
  metrics: ContainerMetrics
}

export type StepStatus = 'running' | 'done' | 'failed'

export type Step = { id?: string; label: string; status: StepStatus }

/** One line of the chat stream. */
export type ChatEvent =
  | {
      type: 'conversation'
      id: string
      title: string
      finding_id: number | null
      container_name?: string | null
      host_key?: string | null
      host_name?: string | null
    }
  | { type: 'text'; text: string }
  /** The model's reasoning before its answer, when the model shows it. */
  | { type: 'thinking'; text: string }
  | { type: 'step'; id: string; label: string; status: StepStatus }
  | { type: 'done'; usage: { input_tokens: number; output_tokens: number } }
  | { type: 'error'; code: string; message: string }

/** `finding_id` is set when the conversation is about a finding; `finding_title` is that finding's
 * title now (null once it is pruned, or if the row could not be read). */
export type Conversation = {
  id: string
  title: string
  updated_at: string
  finding_id: number | null
  finding_title: string | null
  /** The container the conversation is about, when it was started from one (null once that
   * container's history is pruned). */
  container_name?: string | null
  /** The host the conversation is about, when it was started from one: its key for links, and
   * what it is called (null if it has reported no name yet). */
  host_key?: string | null
  host_name?: string | null
  /** The agent is answering in it right now; the answer can be followed at `/stream`. */
  answering?: boolean
}

export type ConversationDetail = Conversation & { available: boolean; messages: StoredMessage[] }

export type StoredMessage = {
  role: 'user' | 'assistant'
  text: string
  steps: { label: string; status: 'done' | 'failed' }[]
  /** The model's reasoning for this answer, when it showed any (redacted, cut). */
  thinking?: string
}

export type AiSettings = {
  configured: boolean
  /** The agent's switch. Off, the provider's settings are kept and nothing is asked of it. */
  active?: boolean
  base_url: string
  model: string
  key_saved: boolean
  key_hint: string | null
  key_rejected_at: string | null
  key_unreadable: boolean
  /** The models the provider last listed for this base URL, or null if it was never asked. */
  models: string[] | null
  models_fetched_at: string | null
  /** Per million tokens, in `currency`; input and output set shows what each run cost. */
  price_in?: number | null
  price_out?: number | null
  /** Cached input tokens; null prices them as input. */
  price_cached?: number | null
  /** The ISO 4217 code the prices are typed in; nothing is converted. */
  currency?: string
  /** When cost metrics were last reset (UTC), or null for never. */
  costs_since?: string | null
  /** Thinking and effort for every run; null is the model's default. */
  thinking?: Thinking | null
  effort?: Effort | null
  /** When a run's provider refused the thinking setting. */
  thinking_refused_at?: string | null
  /** What the saved model was measured to support, or null if it was never checked. */
  capabilities?: Capabilities | null
}

export type Thinking = 'on' | 'off'
export type Effort = 'low' | 'medium' | 'high'

/** What a model was measured to support (Test connection checks it). */
export type Capabilities = {
  /** It reasons with no field at all. */
  reasoned: boolean
  /** Its thinking can be turned on and off. */
  switch: boolean
  /** `reasoning_effort` changes how much it reasons. */
  effort: boolean
  measured_at: string
}

/** A thinking check, as `GET /api/settings/ai/thinking` gives it. */
export type ThinkingCheck = {
  state: 'idle' | 'running' | 'done' | 'failed'
  model: string
  request: number
  max_requests: number
  error: string | null
  capabilities: Capabilities | null
}

export type FindingStatus = 'open' | 'resolved' | 'reviewed'

/** Where the agent is on a finding: `done` once it has written a diagnosis. */
export type AgentState = 'waiting' | 'done' | 'none' | 'failed' | 'off'

export type FindingItem = {
  id: string
  key: string
  subject: string
  title: string
  status: FindingStatus
  agent_state: AgentState
  trigger: 'scheduled' | 'watch'
  first_seen_at: string
  last_seen_at: string
  reviewed_at: string | null
  resolved_at: string | null
  /** The agent conversation about this finding, if one was started. */
  conversation_id: string | null
  /** The subject's own page: a current container's or the host's; null for anything else. */
  subject_link: string | null
}

export type FindingChecks = {
  enabled: boolean
  hour: number
  minute?: number
  watch_enabled: boolean
  last_run_at: string | null
  last_error: string | null
  skipped: null | 'off' | 'key_rejected' | 'unsupported'
  running: boolean
}

export type FindingList = { items: FindingItem[]; open_count: number; checks: FindingChecks }

export type EvidenceLine = { source: 'log' | 'metric'; text: string; at: string | null }

export type FixStatus = 'proposed' | 'approved' | 'running' | 'waiting' | 'done' | 'failed' | 'rejected' | 'stopped'

export type FixStep = { position: number; at: string; tool: string; input: string; output: string; ok: boolean }

export type PermissionLevel = 'observe_only' | 'ask_first' | 'auto_fix'
export type AgentSettings = {
  permission_level: PermissionLevel
  /** Who host commands run as (null while unknown), and why they can't run (null when they can). */
  host_identity?: { user: string; uid: number; gid: number; home: string | null } | null
  host_reason?: string | null
  host_root_only?: string | null
}

/** A command the agent asked the administrator to run on the host. The texts are redacted. */
export type FixRequest = {
  id: number
  command: string
  decided_command: string | null
  edited: boolean
  reason: string
  as_root: boolean
  source: 'agent' | 'decision'
  state: 'pending' | 'running' | 'ran' | 'skipped'
  created_at: string
  decided_at: string | null
  timeout: number | null
  step_position: number | null
  folder: string | null
  skipped_by?: 'admin' | 'auto' | null
  /** 1-based place in the order the agent asked, and how many the fix has. */
  position: number
  total: number
  /** A pending request after the next one: the position of the request it waits for. */
  waits_for: number | null
  /** The next request, when the one just before it ran and didn't exit 0. */
  after_failure: {
    position: number
    outcome: 'exit' | 'refused' | 'stopped' | 'interrupted' | 'failed'
    exit_code: number | null
  } | null
}

export type Verification = 'pending' | 'verified' | 'not_verified' | 'not_seen' | 'not_applicable'

export type Fix = {
  id: number
  finding_id: number | null
  finding_title: string
  kind: 'container' | 'host' | 'repository' | 'docker'
  target_id: string | null
  target_name: string
  summary: string
  prompt: string
  prompt_edited: boolean
  status: FixStatus
  report: string | null
  created_at: string
  decided_at: string | null
  started_at: string | null
  finished_at: string | null
  steps: FixStep[]
  requests?: FixRequest[]
  can_approve: boolean
  cannot_approve: string | null
  /** A proposed fix that does what an earlier fix of this finding did and it failed, or was
   * rolled back, not verified or rejected: a note only, approval is never blocked. */
  repeats?: { fix_id: number; outcome: 'failed' | 'rolled_back' | 'not_verified' | 'rejected'; at: string } | null
  /** The administrator's reason for rejecting this fix, if they gave one. */
  reject_reason?: string | null
  /** What the fix's agent said it achieved once it ended, and why; null when not asked. */
  agent_outcome?: 'applied' | 'partly' | 'not_applied' | null
  agent_reason?: string | null
  /** The approval card's reason line: the level that applies, or that it always asks. */
  approval_reason?: string
  verification?: Verification
  verified_at?: string | null
  approved_by?: 'you' | 'auto-fix' | null
  /** The stopped copy an update kept for rollback, by Docker name. */
  rollback_container?: string | null
  can_rollback?: boolean
  can_discard_rollback?: boolean
  /** Minutes the finding's signal is watched after the fix. */
  verify_minutes?: number
  /** For a fix on a daily check's finding, how many daily checks judged it so far; null
   * when its finding's rule signal is watched instead. */
  verify_checks?: number | null
  /** How many daily checks may judge a fix before it ends as not seen. */
  verify_max_checks?: number
  /** What the newest verification step said: a daily check's verdict and its reason. */
  verify_note?: string | null
  /** Hours a kept copy stays after the fix is verified. */
  rollback_keep_hours?: number
  /** Seconds one host command may run before it is stopped. */
  command_limit_seconds?: number
  /** Run all is at work on this fix's command requests: the page polls and shows it busy. */
  batch_running?: boolean
  /** Most actions (host commands) one fix may take. */
  max_actions?: number
}

export type FindingDetail = FindingItem & {
  diagnosis: string
  suggested_fix: string
  evidence: EvidenceLine[]
  fix: Fix | null
  /** The administrator's reason for marking it reviewed, if they gave one. */
  review_reason?: string | null
}

/** The daily check starts at `hour`:`minute` UTC; `minute` is 0 or 30. */
export type CheckSettings = { enabled: boolean; hour: number; minute?: number; watch_enabled: boolean }

export type OptionValue = number | boolean | string | number[]
export type LimitOption = {
  key: string
  name: string
  type: 'int' | 'float' | 'bool' | 'duration' | 'str' | 'int_list'
  value: OptionValue
  default: OptionValue
  min: number | null
  max: number | null
  unit: string | null
  hint: string
  locked_by_env: boolean
  env: string | null
  /** The logpose argument this option is passed as, or null when Vegapunk reads it itself. */
  logpose: string | null
}
export type LimitGroup = { key: string; title: string; options: LimitOption[] }
export type LimitsState = {
  path: string
  version: string
  error: string | null
  warnings: string[]
  groups: LimitGroup[]
}

export type PromptItem = {
  key: string
  text: string
  default: string
  edited: boolean
  hint: string
  max_length: number
}

export type PromptPreview = { system: string; request: string | null }

export type RunKind = 'check' | 'investigation' | 'proposal' | 'fix' | 'chat' | 'title'

export type RunEventKind = 'request' | 'tool_call' | 'tool_result' | 'notes' | 'answer' | 'error'

export type AgentRun = {
  id: number
  kind: RunKind
  finding_id: number | null
  fix_id: number | null
  conversation_id: string | null
  subject: string | null
  model: string
  started_at: string
  finished_at: string | null
  outcome: string | null
  error: string | null
  requests: number | null
  input_tokens: number | null
  output_tokens: number | null
  cached_tokens: number | null
  reasoning_tokens: number | null
  /** What the run asked of the model's thinking; null where it was left to the model. */
  thinking?: Thinking | null
  effort?: Effort | null
  event_count: number
  tool_calls: number
  cost: number | null
  /** The currency of `cost`. */
  currency: string
  /** Checks only; null while it runs. */
  findings_raised?: number | null
  /** A check started with "Run check now" rather than by the daily schedule. */
  on_demand?: boolean
}

export type AgentRunEvent = {
  position: number
  at: string
  kind: RunEventKind
  name: string | null
  text: string
  /** A tool call's step in plain words ("Read the details of `web`"); absent on other events. */
  label?: string
  /** A tool call's subject: a container's name, "Host", or null for an action or earlier output. */
  subject?: string | null
  /** A tool call as a short phrase ("200 log lines"), to group steps by subject. */
  short?: string
}

export type AgentRunDetail = AgentRun & { events: AgentRunEvent[] }

export type UsageTotals = { runs: number; input_tokens: number; output_tokens: number; cost: number | null }

export type RunUsage = {
  today: UsageTotals
  week: UsageTotals
  by_kind: Record<string, { runs: number; input_tokens: number; output_tokens: number }>
  days_in: string
  /** The currency of the costs. */
  currency: string
  /** The totals count runs from this time (a reset), or null for never. */
  since: string | null
}

/** GET /api/agent/conversations/{id}/details: a chat's side panel. */
export type ChatDetails = {
  answers: number
  failed: number
  model: string | null
  thinking: 'on' | 'off' | null
  effort: 'low' | 'medium' | 'high' | null
  tokens: { input: number; cached: number; output: number; reasoning: number }
  cost: number | null
  priced: boolean
  /** The currency of `cost`. */
  currency: string
  /** Tokens and cost count answers from this time (a reset), or null for never. */
  since: string | null
  context: { used: number | null; budget: number; compact_at: number }
  average_seconds: number | null
  /** Tokens out per second of answering, tool calls included. */
  tokens_per_second: number | null
  /** The chat's title, read again after every answer (a new chat's title comes after its first). */
  title: string
  first_at: string | null
  last_at: string | null
  keep_days: number
}

/** An access token for external agents (MCP), as Settings > Access lists it. Never the token. */
export type AccessToken = {
  id: number
  name: string
  scopes: string[]
  created_at: string
  /** null: never expires. */
  expires_at: string | null
  expired: boolean
  last_used_at: string | null
}

export type AccessUse = { tool: string; at: string; token_id: number; token_name: string }

export type AccessState = { tokens: AccessToken[]; uses: AccessUse[]; max_tokens: number }

/** The answer to making a token: the only time the token itself is sent. */
export type AccessCreated = AccessState & { token: string; id: number }

/** The Web search tab: whether the agent may search, through which SearXNG, and the sites checks may open. */
export type WebSettings = {
  enabled: boolean
  searxng_url: string | null
  trusted_sites: string[]
}

export type TraceDestination = 'langfuse' | 'otlp'
export type LangfuseRegion = 'eu' | 'us' | 'self'

export type TracePass = {
  at: string
  sent: number
  dropped: number
  caught_up: boolean
  error: string | null
}

/** Trace export, as the server gives it: secrets only as hints. */
export type TraceSettings = {
  enabled: boolean
  destination: TraceDestination
  langfuse_region: LangfuseRegion
  langfuse_url: string | null
  public_key: string | null
  secret_set: boolean
  secret_hint: string | null
  /** Saved for another address than the one saved now: it must be typed again. */
  secret_moved: boolean
  headers_moved: boolean
  otlp_url: string | null
  otlp_headers: { name: string; hint: string }[]
  capture_content: boolean
  interval_minutes: number
  configured: boolean
  last_pass: TracePass | null
}
