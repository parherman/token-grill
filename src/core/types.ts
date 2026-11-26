export type ProviderKind = 'codex' | 'claude' | 'kiro' | 'antigravity' | 'copilot' | 'opencode-go' | 'deepseek' | 'kimi' | 'cursor';
export type AccentColor = 'blue' | 'teal' | 'green' | 'yellow' | 'orange' | 'red' | 'pink' | 'purple' | 'slate';
export type AccentValue = AccentColor | `#${string}`;
export type AccountApp = 'codex-cli' | 'claude-code' | 'kiro-cli' | 'antigravity' | 'opencode' | 'github-cli' | 'copilot-cli' | 'keyring' | 'claude-settings' | 'kimi-cli' | 'cursor' | 'cursor-agent';
export type PanelPercentageMode = 'remaining' | 'used';
export type PanelDisplayStyle = 'text' | 'ring' | 'bar';
type ConnectionState = 'unknown' | 'ready' | 'local' | 'stale' | 'error' | 'disabled';
export type CanonicalQuotaWindow = 'five-hour' | 'weekly' | 'monthly' | 'other';
export type ProviderErrorCode =
    | 'auth-missing'
    | 'auth-expired'
    | 'auth-invalid'
    | 'unsupported-account'
    | 'dependency'
    | 'permission'
    | 'offline'
    | 'timeout'
    | 'rate-limited'
    | 'http'
    | 'response-shape'
    | 'local-history'
    | 'internal';
type RefreshPhase = 'idle' | 'queued' | 'fetching-limits' | 'fetching-reset-credits' | 'scanning-history';
type RefreshOutcome = 'changed' | 'unchanged' | 'partial' | 'failed';
type RefreshSource = 'limits' | 'reset-credits' | 'history';
type SourceResult = 'success' | 'failed';
type Recovery = 'retry' | 'reauthenticate' | 'edit-provider' | 'none';
export type PaceLevel = 'high' | 'on-track' | 'low';
type AlertKind = 'milestone' | 'low-balance' | 'test';

export interface ErrorInfo {
    code: ProviderErrorCode;
    messageId: string;
    params: Record<string, string>;
    recovery: Recovery;
}

export interface PaceState {
    state: PaceLevel;
    runsOutAt: number | null;
}

export interface TopBarSelection {
    automatic: boolean;
    limits: string[];
}

export interface Balance {
    amount: number;
    currency: string;
}

export interface ProviderInstance {
    schemaVersion: 2;
    id: string;
    kind: ProviderKind;
    app: AccountApp;
    displayName: string;
    accent: AccentValue;
    enabled: boolean;
    sortOrder: number;
    accountHome: string;
    authFileOverride: string | null;
    sessionsDirectoryOverride: string | null;
    liveUsageEnabled: boolean;
    localHistoryEnabled: boolean;
    topBar: TopBarSelection;
    lowBalance: number | null;
    showPace: boolean;
    renewSignIn: boolean;
}

export type AccountDraft = Pick<ProviderInstance, 'kind' | 'app' | 'accountHome' | 'displayName'> & {apiKey?: string};

type CandidateStatus = 'ready' | 'already-added' | 'nothing-to-track' | 'uses-other-app';

export interface Candidate {
    kind: ProviderKind | null;
    app: AccountApp;
    accountHome: string;
    label: string;
    status: CandidateStatus;
    duplicateOf: string | null;
}

export interface UsageWindow {
    id: string;
    canonicalWindow: CanonicalQuotaWindow;
    label: string;
    used: number | null;
    limit: number | null;
    percent: number | null;
    resetAt: number | null;
    startsWithNextMessage?: true;
    durationSeconds: number | null;
    unit: 'credits' | null;
}

export interface SnapshotWindow extends UsageWindow {
    key: string;
    pace: PaceState | null;
}

type HistoryState = 'unsupported' | 'off' | 'waiting' | 'updating' | 'failed' | 'ready';

export interface HistoryMetrics {
    state: HistoryState;
    todayTokens: number;
    monthTokens: number;
    monthCost: number | null;
}

export interface LimitResetCredit {
    title: string | null;
    expiresAt: number | null;
}

export interface LimitResetCreditSummary {
    availableCount: number;
    credits: LimitResetCredit[];
    fetchedAt: number;
    stale: boolean;
    error: ErrorInfo | null;
}

interface TokenTotals {
    input: number;
    output: number;
    cachedInput: number;
    cacheWrite: number;
    reasoning: number;
    total: number;
}

export interface ProviderSnapshot {
    providerId: string;
    state: ConnectionState;
    lastUpdated: number | null;
    errorInfo: ErrorInfo | null;
    plan: string | null;
    account: string | null;
    windows: SnapshotWindow[];
    balance: Balance | null;
    totals: TokenTotals;
    todayTotals: TokenTotals;
    monthTotals: TokenTotals;
    todayCost: number | null;
    monthCost: number | null;
    quotaFetchedAt: number | null;
    localHistoryUpdatedAt: number | null;
    resetCredits: LimitResetCreditSummary | null;
    pace: PaceState | null;
    shownLimits: string[];
    history: HistoryMetrics;
    homeIsDefault: boolean;
    signIn: SignInView | null;
}

// The CLI login that the service opens in a terminal for the account.
export interface SignInView {
    login: string;
    home: {variable: string; path: string} | null;
}

export interface ProviderRuntimeState {
    phase: RefreshPhase;
    outcome: RefreshOutcome | null;
    completedAt: number | null;
    sources: Record<RefreshSource, SourceResult | null>;
}

export interface Settings {
    refreshIntervalSeconds: number;
    alertsEnabled: boolean;
    alertStepPercent: number;
    journalDiagnostics: boolean;
}

export interface ServiceState {
    schema: 1;
    apiVersion: number;
    serviceVersion: string;
    paused: boolean;
    settings: Settings;
    accounts: ProviderInstance[];
    snapshots: Record<string, ProviderSnapshot>;
    runtime: Record<string, ProviderRuntimeState>;
}

export interface ImportResult {
    imported: number;
    refused: boolean;
}

export interface Alert {
    schema: 1;
    kind: AlertKind;
    accountId: string;
    window: UsageWindow | null;
    fraction: number | null;
    balance: Balance | null;
    lowBalance: number | null;
    at: number;
}

export const BALANCE_KEY = 'balance';

export const ACCENTS: AccentColor[] = ['blue', 'teal', 'green', 'yellow', 'orange', 'red', 'pink', 'purple', 'slate'];
