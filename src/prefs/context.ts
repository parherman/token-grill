import type Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {ServiceCallError, type ClientHandlers, type ServiceClient} from '../client.js';
import {isCancellation} from '../core/gio.js';
import type {ProviderInstance, Settings, SnapshotWindow} from '../core/types.js';

type Change = 'status' | 'accounts' | 'settings';
type PrefsLogger = Pick<Console, 'warn' | 'error'>;
type CallFailure = ServiceCallError | GLib.Error;

interface Reply<T> {
    done?: (value: T) => void;
    failed?: (error: CallFailure) => void;
    cancellable?: Gio.Cancellable;
}

export class PrefsContext implements ClientHandlers {
    readonly client: ServiceClient;
    readonly cancellable = new Gio.Cancellable();
    private readonly _listeners = new Map<Change, Set<() => void>>();

    constructor(
        readonly window: Adw.PreferencesWindow,
        readonly extensionPath: string,
        readonly logger: PrefsLogger,
        createClient: (handlers: ClientHandlers, cancellable: Gio.Cancellable) => ServiceClient
    ) {
        this.client = createClient(this, this.cancellable);
    }

    get accounts(): ProviderInstance[] {
        return this.client.state?.accounts ?? [];
    }

    get settings(): Settings | null {
        return this.client.state?.settings ?? null;
    }

    windows(accountId: string): SnapshotWindow[] {
        return this.client.state?.snapshots[accountId]?.windows ?? [];
    }

    watch(change: Change, listener: () => void): () => void {
        const listeners = this._listeners.get(change) ?? new Set();
        listeners.add(listener);
        this._listeners.set(change, listeners);
        return () => listeners.delete(listener);
    }

    request<T>(work: (client: ServiceClient) => Promise<T>, {done, failed, cancellable = this.cancellable}: Reply<T> = {}): void {
        if (this.client.status !== 'connected' || cancellable.is_cancelled())
            return;
        work(this.client).then(value => {
            if (this._stopped(cancellable))
                return;
            done?.(value);
        }, (error: unknown) => {
            if (this._stopped(cancellable) || isCancellation(error))
                return;
            if (!(error instanceof ServiceCallError || error instanceof GLib.Error)) {
                this.logger.error(error);
                return;
            }
            this.logger.warn(error);
            failed?.(error);
        });
    }

    destroy(): void {
        this.cancellable.cancel();
        this._listeners.clear();
    }

    onStatus(): void {
        this._emit('status');
        if (this.client.status === 'connected') {
            this._emit('accounts');
            this._emit('settings');
        }
    }

    onAccountsChanged(): void {
        this._emit('accounts');
    }

    onSettingsChanged(): void {
        this._emit('settings');
    }

    private _stopped(cancellable: Gio.Cancellable): boolean {
        return this.cancellable.is_cancelled() || cancellable.is_cancelled();
    }

    private _emit(change: Change): void {
        if (this.cancellable.is_cancelled())
            return;
        for (const listener of [...this._listeners.get(change) ?? []])
            listener();
    }
}
