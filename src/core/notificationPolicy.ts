import {formatMoney, limitName} from './display.js';
import {formatText, type Translator} from './i18n.js';
import {providerMetadata} from './providerMetadata.js';
import {resetText} from './timeMath.js';
import type {Alert, Balance, PanelPercentageMode, ProviderInstance, ProviderSnapshot, UsageWindow} from './types.js';

export interface NotificationText {
    source: string;
    title: string;
    body: string;
}

const PREVIEW_CONSUMED = 0.34;

function sourceTitle(tr: Translator, serviceLabel: string, accountName: string): string {
    return formatText(tr._('%s - %s'), serviceLabel, accountName);
}

function readingTitle(tr: Translator, window: Pick<UsageWindow, 'id' | 'canonicalWindow' | 'label'>, consumed: number, mode: PanelPercentageMode): string {
    const {_} = tr;
    const clamped = Math.max(0, Math.min(1, consumed));
    const name = limitName(tr, window);
    if (mode === 'remaining')
        return formatText(_('%s: %d%% left'), name, Math.round((1 - clamped) * 100));
    return formatText(_('%s: %d%% used'), name, Math.round(clamped * 100));
}

type Reading = Omit<NotificationText, 'source'>;

function balanceNotificationText(tr: Translator, lowBalance: number, balance: Balance): Reading {
    const {_} = tr;
    return {
        title: formatText(_('Balance: %s left'), formatMoney(balance, 2)),
        body: formatText(_('Below your %s warning'), formatMoney({amount: lowBalance, currency: balance.currency}, 2)),
    };
}

function testNotificationText(
    tr: Translator,
    instance: Pick<ProviderInstance, 'kind'>,
    snapshot: Pick<ProviderSnapshot, 'windows' | 'shownLimits'> | null,
    mode: PanelPercentageMode,
    now: number
): Reading {
    const {_} = tr;
    const windows = snapshot?.windows ?? [];
    const window = windows.find(item => snapshot?.shownLimits.includes(item.key)) ?? windows[0] ?? null;
    const preview = {id: '', canonicalWindow: providerMetadata(instance.kind).quotaWindows[0] ?? 'other', label: '', resetAt: null};
    const consumed = window?.percent ?? PREVIEW_CONSUMED;
    return {
        title: readingTitle(tr, window ?? preview, consumed, mode),
        body: formatText(_('Test notification - %s'), resetText(tr, window?.resetAt ?? null, now)),
    };
}

function alertReading(
    tr: Translator,
    alert: Pick<Alert, 'kind' | 'window' | 'fraction' | 'balance' | 'lowBalance'>,
    instance: Pick<ProviderInstance, 'kind'>,
    snapshot: Pick<ProviderSnapshot, 'windows' | 'shownLimits'> | null,
    mode: PanelPercentageMode,
    now: number
): Reading | null {
    switch (alert.kind) {
    case 'milestone':
        if (alert.window === null || alert.fraction === null)
            return null;
        return {title: readingTitle(tr, alert.window, alert.fraction, mode), body: resetText(tr, alert.window.resetAt, now)};
    case 'low-balance':
        if (alert.balance === null || alert.lowBalance === null)
            return null;
        return balanceNotificationText(tr, alert.lowBalance, alert.balance);
    case 'test':
        return testNotificationText(tr, instance, snapshot, mode, now);
    default:
        return null;
    }
}

export function alertText(
    tr: Translator,
    alert: Pick<Alert, 'kind' | 'window' | 'fraction' | 'balance' | 'lowBalance'>,
    instance: Pick<ProviderInstance, 'kind' | 'displayName'>,
    snapshot: Pick<ProviderSnapshot, 'windows' | 'shownLimits'> | null,
    mode: PanelPercentageMode,
    now: number
): NotificationText | null {
    const reading = alertReading(tr, alert, instance, snapshot, mode, now);
    if (!reading)
        return null;
    return {source: sourceTitle(tr, providerMetadata(instance.kind).label, instance.displayName), ...reading};
}
