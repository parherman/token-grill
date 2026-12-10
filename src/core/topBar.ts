import {limitName} from './display.js';
import type {Translator} from './i18n.js';
import {BALANCE_KEY} from './types.js';
import type {
    AccentValue,
    Balance,
    PaceLevel,
    ProviderInstance,
    ProviderKind,
    ProviderSnapshot,
    SnapshotWindow,
    TopBarSelection,
} from './types.js';

export interface TopBarAccount {
    id: string;
    name: string;
    accent: AccentValue;
    limits: SnapshotWindow[];
    balance: Balance | null;
    low: boolean;
    missing: boolean;
    pace: PaceLevel | null;
}

export interface TopBarGroup {
    kind: ProviderKind;
    accounts: TopBarAccount[];
}

export function isShown(instance: Pick<ProviderInstance, 'topBar'>): boolean {
    return instance.topBar.automatic || instance.topBar.limits.length > 0;
}

export function topBarSummary(tr: Translator, selection: TopBarSelection, windows: SnapshotWindow[]): string {
    const {_} = tr;
    if (selection.automatic)
        return _('Picked automatically');
    if (!selection.limits.length)
        return _('Not in the top bar');
    return selection.limits.map(key => {
        if (key === BALANCE_KEY)
            return _('Balance');
        const window = windows.find(item => item.key === key);
        if (window)
            return limitName(tr, window);
        const canonical = (['five-hour', 'weekly', 'monthly'] as const).find(name => name === key);
        return canonical ? limitName(tr, {id: canonical, canonicalWindow: canonical, label: ''}) : key.replaceAll('_', ' ');
    }).join(', ');
}

export function topBarGroups(providers: ProviderInstance[], snapshots: Map<string, ProviderSnapshot>): TopBarGroup[] {
    const groups: TopBarGroup[] = [];
    for (const provider of providers) {
        if (!provider.enabled || !isShown(provider))
            continue;
        let group = groups.find(item => item.kind === provider.kind);
        if (!group) {
            group = {kind: provider.kind, accounts: []};
            groups.push(group);
        }
        const snapshot = snapshots.get(provider.id) ?? null;
        const limits = snapshot ? snapshot.windows.filter(window => snapshot.shownLimits.includes(window.key)) : [];
        const showsBalance = provider.topBar.limits.includes(BALANCE_KEY) || limits.some(window => window.key === BALANCE_KEY);
        const balance = showsBalance ? snapshot?.balance ?? null : null;
        const low = balance !== null && provider.lowBalance !== null && balance.amount < provider.lowBalance;
        const pace = provider.showPace ? snapshot?.pace?.state ?? null : null;
        group.accounts.push({id: provider.id, name: provider.displayName, accent: provider.accent, limits, balance, low, missing: !limits.length && !balance, pace});
    }
    return groups;
}
