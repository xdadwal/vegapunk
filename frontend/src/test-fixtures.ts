import type {
  AgentRun,
  AiSettings,
  ContainerDetail,
  ContainerItem,
  FindingDetail,
  FindingItem,
  FindingList,
  Fix,
  GitHubState,
  Host,
  HostDetail,
  HostSeries,
  Repo,
  Source,
} from './types'

export const GIB = 1024 ** 3

export const SOURCE_OK: Source = {
  ok: true,
  stale: false,
  last_success_at: new Date().toISOString(),
  error: null,
}

export const SOURCE_NEVER: Source = {
  ok: false,
  stale: false,
  last_success_at: null,
  error: null,
}

export function hostPayload(over: Partial<Host> = {}): Host {
  const now = Date.now()
  return {
    now: new Date(now).toISOString(),
    hostname: 'nas-01',
    os: 'TrueNAS SCALE',
    kernel: '6.1',
    docker_version: '29.0',
    cpu_count: 8,
    boot_time: new Date(now - 41 * 86400_000).toISOString(),
    latest: {
      observed_at: new Date(now - 4000).toISOString(),
      cpu_pct: 23,
      mem_used: 4 * GIB,
      mem_total: 16 * GIB,
      disk_used: 8 * GIB,
      disk_total: 20 * GIB,
    },
    containers: { total: 12, running: 11, needs_attention: 1 },
    capture: {
      interval_seconds: 15,
      sources: { host: SOURCE_OK, docker: SOURCE_OK },
    },
    ...over,
  }
}

export function metricsPayload(count = 4) {
  const start = Date.now() - count * 15_000
  return {
    range: '1h',
    resolution_seconds: 15,
    points: Array.from({ length: count }, (_, i) => ({
      ts: new Date(start + i * 15_000).toISOString(),
      cpu_pct: 10 + i,
      mem_pct: 25 + i,
      disk_pct: 40,
    })),
  }
}

export function containerItem(over: Partial<ContainerItem> = {}): ContainerItem {
  return {
    id: 'abc',
    name: 'web',
    image: 'nginx:1',
    state: 'running',
    health: null,
    status: 'online',
    removed: false,
    restart_count: 0,
    started_at: new Date(Date.now() - 3 * 3600_000).toISOString(),
    cpu_pct: 5,
    mem_used: 512 * 1024 ** 2,
    mem_limit: GIB,
    stopped_at: null,
    exit_code: null,
    ...over,
  }
}

export function detailPayload(over: Partial<ContainerDetail> = {}, range = '1h'): ContainerDetail {
  const start = Date.now() - 4 * 15_000
  return {
    ...containerItem(over),
    conversation_id: null,
    now: new Date().toISOString(),
    seen_at: new Date(Date.now() - 4000).toISOString(),
    restarts_24h: 0,
    ...over,
    metrics: {
      range,
      resolution_seconds: 15,
      points: Array.from({ length: 4 }, (_, i) => ({
        ts: new Date(start + i * 15_000).toISOString(),
        cpu_pct: 1 + i,
        mem_used: (100 + i * 10) * 1024 ** 2,
        mem_limit: GIB,
        net_rx: 2048 * (i + 1),
        net_tx: 1024 * (i + 1),
        disk_read: 0,
        disk_write: 4096 * i,
      })),
    },
  }
}

export function hostDetail(over: Partial<HostDetail> = {}): HostDetail {
  return {
    configured: true,
    available: true,
    error: null,
    observed_at: new Date(Date.now() - 4000).toISOString(),
    cpu_model: 'Intel(R) N100',
    load: { '1': 0.47, '5': 0.4, '15': 0.29 },
    swap: { used: GIB, total: 4 * GIB },
    cores: [
      { name: '0', pct: 12 },
      { name: '1', pct: 87.5 },
    ],
    filesystems: [
      { mount: '/', device: '/dev/sda1', fstype: 'ext4', used: 40 * GIB, total: 100 * GIB },
      { mount: '/mnt/tank', device: 'tank', fstype: 'zfs', used: 950 * GIB, total: 1000 * GIB },
    ],
    disks: [{ name: 'sda', disk_read: 2048, disk_write: 3 * 1024 ** 2 }],
    interfaces: [{ name: 'eth0', net_rx: 5 * 1024, net_tx: 1024 }],
    temperatures: [
      { name: 'coretemp Package id 0', temp: 45.5, temp_high: 80, temp_crit: 100 },
      { name: 'nvme Composite', temp: 38, temp_high: null, temp_crit: null },
    ],
    ...over,
  }
}

/** A metric's history: each instance gets the same four times, 15 s apart, and these values. */
export function hostSeries(metric: string, instances: Record<string, (number | null)[]>, range = '1h'): HostSeries {
  const start = Date.now() - 4 * 15_000
  return {
    metric,
    range,
    resolution_seconds: 15,
    instances: Object.entries(instances).map(([instance, values]) => ({
      instance,
      points: values.map((value, i) => ({ ts: new Date(start + i * 15_000).toISOString(), value })),
    })),
  }
}

export function repo(over: Partial<Repo> = {}): Repo {
  return {
    id: 1,
    owner: 'Acme',
    name: 'Web',
    url: 'https://github.com/Acme/Web',
    description: 'The web app',
    default_branch: 'main',
    private: false,
    latest: {
      tag: 'v2.1.0',
      name: 'Release v2.1.0',
      published_at: '2026-11-20T10:00:00Z',
      url: 'https://github.com/Acme/Web/releases/tag/v2.1.0',
    },
    checked_at: '2026-11-29T10:00:00Z',
    error: null,
    ...over,
  }
}

export function gitHubState(over: Partial<GitHubState> = {}): GitHubState {
  return { token_saved: false, token_hint: null, repos: [{ ...repo(), containers: ['web'] }], ...over }
}

export function aiSettings(over: Partial<AiSettings> = {}): AiSettings {
  return {
    configured: false,
    active: false,
    base_url: 'https://api.openai.com/v1',
    model: '',
    key_saved: false,
    key_hint: null,
    key_rejected_at: null,
    key_unreadable: false,
    models: null,
    models_fetched_at: null,
    ...over,
  }
}

/** AI settings as they look once a provider has been saved. */
export const CONFIGURED = aiSettings({
  configured: true,
  active: true,
  base_url: 'https://api.example.com/v1',
  model: 'gpt-x',
  key_saved: true,
  key_hint: '…1234',
})

export function findingItem(over: Partial<FindingItem> = {}): FindingItem {
  return {
    id: 'f1',
    key: 'restart:web',
    subject: 'web',
    title: 'web keeps restarting',
    status: 'open',
    agent_state: 'done',
    trigger: 'watch',
    first_seen_at: '2026-11-26T15:00:00Z',
    last_seen_at: '2026-11-26T15:00:00Z',
    reviewed_at: null,
    resolved_at: null,
    conversation_id: null,
    subject_link: null,
    ...over,
  }
}

export function findingList(items: FindingItem[] = [], over: Partial<FindingList['checks']> = {}): FindingList {
  return {
    items,
    open_count: items.filter((f) => f.status === 'open').length,
    checks: {
      enabled: true,
      hour: 2,
      watch_enabled: true,
      last_run_at: null,
      last_error: null,
      skipped: null,
      running: false,
      ...over,
    },
  }
}

export function findingDetail(over: Partial<FindingDetail> = {}): FindingDetail {
  return {
    ...findingItem(),
    diagnosis: 'The web container exits with code 137 every few minutes.',
    suggested_fix: 'Raise the memory limit to 1 GiB.',
    evidence: [
      { source: 'log', text: 'fatal: out of memory', at: '2026-11-26T13:48:02Z' },
      { source: 'metric', text: 'Memory at 98% of its limit', at: null },
    ],
    fix: null,
    ...over,
  }
}

export function fixFixture(over: Partial<Fix> = {}): Fix {
  return {
    id: 7,
    finding_id: 1,
    finding_title: 'web keeps restarting',
    kind: 'container',
    target_id: 'abc123',
    target_name: 'web',
    summary: 'Restart web with a larger memory limit.',
    prompt: 'Restart the web container.',
    prompt_edited: false,
    status: 'proposed',
    report: null,
    created_at: '2026-11-26T15:00:00Z',
    decided_at: null,
    started_at: null,
    finished_at: null,
    steps: [],
    can_approve: true,
    cannot_approve: null,
    ...over,
  }
}

export function agentRun(over: Partial<AgentRun> = {}): AgentRun {
  return {
    id: 7,
    kind: 'investigation',
    finding_id: 1,
    fix_id: null,
    conversation_id: null,
    subject: 'web',
    model: 'gpt-x',
    started_at: '2026-11-26T15:01:02Z',
    finished_at: '2026-11-26T15:01:40Z',
    outcome: 'done',
    error: null,
    requests: 3,
    input_tokens: 12345,
    output_tokens: 678,
    cached_tokens: 0,
    reasoning_tokens: 0,
    event_count: 4,
    tool_calls: 2,
    cost: null,
    currency: 'USD',
    ...over,
  }
}
