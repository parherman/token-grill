import type Gio from 'gi://Gio';

import type {ImportResult, ServiceState} from './types.js';

interface LegacySettings {
    providerInstancesJson: string;
    configurationVersion: number;
    activeProviderId: string;
    refreshIntervalSeconds: number;
    notificationsEnabled: boolean;
    notificationStepPercent: number;
    diagnosticsJournal: boolean;
}

type LegacySettingsSource = Pick<Gio.Settings, 'get_string' | 'get_uint' | 'get_boolean' | 'set_string'>;

interface ImportingClient {
    readonly state: Pick<ServiceState, 'accounts'> | null;
    importAccounts(legacy: LegacySettings): Promise<ImportResult>;
}

const ACCOUNTS_KEY = 'provider-instances-json';
const NO_ACCOUNTS = '[]';

function legacySettings(settings: LegacySettingsSource): LegacySettings {
    return {
        providerInstancesJson: settings.get_string(ACCOUNTS_KEY),
        configurationVersion: settings.get_uint('configuration-version'),
        activeProviderId: settings.get_string('active-provider-id'),
        refreshIntervalSeconds: settings.get_uint('refresh-interval-seconds'),
        notificationsEnabled: settings.get_boolean('notifications-enabled'),
        notificationStepPercent: settings.get_uint('notification-step-percent'),
        diagnosticsJournal: settings.get_boolean('diagnostics-journal'),
    };
}

function hasLegacyAccounts(settings: LegacySettingsSource): boolean {
    return settings.get_string(ACCOUNTS_KEY).trim() !== NO_ACCOUNTS;
}

export async function importOnce(settings: LegacySettingsSource, client: ImportingClient): Promise<void> {
    const state = client.state;
    if (state === null || state.accounts.length > 0 || !hasLegacyAccounts(settings))
        return;
    await client.importAccounts(legacySettings(settings));
}

export async function migrateOnce(
    settings: LegacySettingsSource, client: ImportingClient, cancellable: Pick<Gio.Cancellable, 'is_cancelled'>
): Promise<void> {
    if (client.state === null || !hasLegacyAccounts(settings))
        return;
    const result = await client.importAccounts(legacySettings(settings));
    if (result.refused || cancellable.is_cancelled())
        return;
    settings.set_string(ACCOUNTS_KEY, NO_ACCOUNTS);
}
