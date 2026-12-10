import Clutter from 'gi://Clutter';
import GObject from 'gi://GObject';
import Pango from 'gi://Pango';
import St from 'gi://St';

import {gettext as _, ngettext} from 'resource:///org/gnome/shell/extensions/extension.js';
import {formatTime} from 'resource:///org/gnome/shell/misc/dateUtils.js';
import * as Animation from 'resource:///org/gnome/shell/ui/animation.js';
import * as BarLevel from 'resource:///org/gnome/shell/ui/barLevel.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {displayLabel, displayPercent, formatMoney, limitName, pressureClass} from '../core/display.js';
import {formatText} from '../core/i18n.js';
import {paceLine, type PaceLine} from '../core/pace.js';
import {creditExpiryText, errorText, historySummary, refreshStatusText, windowCaption} from '../core/popupModel.js';
import {canRenewSignIn, providerMetadata} from '../core/providerMetadata.js';
import {tidyClock} from '../core/timeMath.js';
import {isShown} from '../core/topBar.js';
import type {
    LimitResetCreditSummary,
    PanelPercentageMode,
    ProviderInstance,
    ProviderRuntimeState,
    ProviderSnapshot,
    SnapshotWindow,
} from '../core/types.js';
import {paceGicon, providerMark} from './accountChip.js';
import {TRANSLATOR} from './translator.js';

const DIMMED_OPACITY = 140;
const MAX_LIMIT_ROWS = 40;
const MAX_CREDIT_ROWS = 20;

interface ProviderDetailActions {
    refreshProvider(providerId: string): void;
    toggleLimit(providerId: string, key: string): void;
    setAutomatic(providerId: string, on: boolean): void;
    setRenewSignIn(providerId: string, on: boolean): void;
    signIn(providerId: string): void;
}

interface LimitRow {
    key: string;
    title: string;
    window: SnapshotWindow | null;
}

function label(text: string, styleClass: string, params: Partial<St.Label.ConstructorProps> = {}): St.Label {
    return new St.Label({text, style_class: styleClass, y_align: Clutter.ActorAlign.CENTER, ...params});
}

function wrappingLabel(styleClass: string, params: Partial<St.Label.ConstructorProps> = {}): St.Label {
    const actor = label('', styleClass, params);
    actor.clutter_text.line_wrap = true;
    actor.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
    return actor;
}

function clockLabel(timestamp: number): string {
    return tidyClock(formatTime(new Date(timestamp), {timeOnly: true}));
}

function dateTimeLabel(timestamp: number): string {
    const date = new Date(timestamp);
    const time = tidyClock(formatTime(date));
    const now = new Date();
    // Shell formats future dates and times less than 24 hours old as a clock time.
    if (now.getTime() - timestamp < 86400000 && date.toDateString() !== now.toDateString()) {
        const day = date.toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'});
        // Translators: The first %s is the date and the second %s is the time.
        return formatText(_('%s, %s'), day, time);
    }
    return time;
}

export class StaticMenuItem extends PopupMenu.PopupBaseMenuItem {
    static {
        GObject.registerClass({GTypeName: 'TokenGrillStaticMenuItem'}, this);
    }

    constructor(styleClass: string) {
        super({reactive: true, activate: false, hover: false, can_focus: false, style_class: styleClass});
        this.track_hover = false;
    }
}

class IdentityItem extends StaticMenuItem {
    static {
        GObject.registerClass({GTypeName: 'TokenGrillIdentityItem'}, this);
    }

    private _markBin: St.Bin;
    private _title: St.Label;
    private _subtitle: St.Label;
    private _status: St.Label;
    private _spinner: Animation.Spinner;
    private _refreshButton: St.Button;
    private _busy = false;

    constructor(onRefresh: () => void) {
        super('tokengrill-identity');
        this._markBin = new St.Bin({y_align: Clutter.ActorAlign.CENTER});
        this.add_child(this._markBin);

        const text = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'tokengrill-identity-text',
        });
        this._title = label('', 'tokengrill-title');
        this._subtitle = wrappingLabel('tokengrill-caption');
        this._status = wrappingLabel('tokengrill-caption');
        text.add_child(this._title);
        text.add_child(this._subtitle);
        text.add_child(this._status);
        this.add_child(text);

        this._spinner = new Animation.Spinner(16, {animate: true, hideOnStop: true});
        this._spinner.y_align = Clutter.ActorAlign.CENTER;
        this.add_child(this._spinner);

        this._refreshButton = new St.Button({
            style_class: 'icon-button flat',
            can_focus: true,
            y_align: Clutter.ActorAlign.CENTER,
            child: new St.Icon({icon_name: 'view-refresh-symbolic'}),
            accessible_name: _('Refresh This Account'),
        });
        this._refreshButton.connectObject('clicked', () => onRefresh(), this._refreshButton);
        this.add_child(this._refreshButton);
    }

    setMark(actor: Clutter.Actor): void {
        this._markBin.get_child()?.destroy();
        this._markBin.set_child(actor);
    }

    setText(title: string, subtitle: string, status: string): void {
        this._title.set_text(title);
        this._subtitle.set_text(subtitle);
        this._status.set_text(status);
    }

    setBusy(busy: boolean): void {
        if (busy === this._busy)
            return;
        this._busy = busy;
        this._refreshButton.visible = !busy;
        if (busy)
            this._spinner.play();
        else
            this._spinner.stop();
    }
}

class WindowItem extends PopupMenu.PopupBaseMenuItem {
    static {
        GObject.registerClass({GTypeName: 'TokenGrillWindowItem'}, this);
    }

    private _title: string;
    private _onSelect: () => void;
    private _warning: St.Icon;
    private _value: St.Label;
    private _meter: BarLevel.BarLevel;
    private _caption: St.Label;
    private _extensionPath: string;
    private _pace: St.BoxLayout;
    private _paceIcon: St.Icon;
    private _paceText: St.Label;

    constructor(extensionPath: string, title: string, onSelect: () => void) {
        super({style_class: 'tokengrill-window-item'});
        this._extensionPath = extensionPath;
        this._title = title;
        this._onSelect = onSelect;
        this.setOrnament(PopupMenu.Ornament.NONE);

        const box = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, x_expand: true, style_class: 'tokengrill-window-box'});
        const head = new St.BoxLayout({x_expand: true});
        const nameLabel = label(title, 'tokengrill-window-name', {x_expand: true});
        this._warning = new St.Icon({icon_name: 'dialog-warning-symbolic', style_class: 'popup-menu-icon', visible: false});
        this._value = label('-', 'tokengrill-value');
        head.add_child(nameLabel);
        head.add_child(this._warning);
        head.add_child(this._value);

        this._meter = new BarLevel.BarLevel({
            style_class: 'slider tokengrill-meter',
            x_expand: true,
            reactive: false,
            can_focus: false,
            accessible_name: _('%s usage').format(title),
        });
        this._caption = wrappingLabel('tokengrill-caption');
        this._pace = new St.BoxLayout({style_class: 'tokengrill-pace', visible: false});
        this._paceIcon = new St.Icon({icon_size: 16, y_align: Clutter.ActorAlign.START});
        this._paceText = wrappingLabel('tokengrill-caption', {x_expand: true});
        this._pace.add_child(this._paceIcon);
        this._pace.add_child(this._paceText);
        box.add_child(head);
        box.add_child(this._meter);
        box.add_child(this._caption);
        box.add_child(this._pace);
        this.add_child(box);
        this.label_actor = nameLabel;
    }

    private _updatePace(pace: PaceLine | null): void {
        this._pace.visible = pace !== null;
        if (!pace)
            return;
        this._paceIcon.gicon = paceGicon(this._extensionPath, pace.state);
        this._paceText.set_text(pace.text);
    }

    override activate(_event: Clutter.Event): void {
        this._onSelect();
    }

    update(window: SnapshotWindow | null, caption: string, mode: PanelPercentageMode, shown: boolean, automatic: boolean, pace: PaceLine | null): void {
        const percent = displayPercent(window, mode);
        const pressure = pressureClass(window);
        const value = window ? displayLabel(TRANSLATOR, window, mode) : _('Unavailable');
        this._value.set_text(value);
        this._meter.value = percent ?? 0;
        this._meter.visible = percent !== null;
        this._caption.set_text(shown && automatic ? formatText(_('%s - chosen automatically'), caption) : caption);
        for (const actor of [this._meter, this._value]) {
            actor.remove_style_class_name('tokengrill-warning');
            actor.remove_style_class_name('tokengrill-critical');
            if (pressure !== 'neutral')
                actor.add_style_class_name(`tokengrill-${pressure}`);
        }
        this._warning.visible = pressure !== 'neutral';
        this.setOrnament(shown ? PopupMenu.Ornament.CHECK : PopupMenu.Ornament.NONE);
        this._updatePace(pace);

        const parts = [this._title, value];
        if (window)
            parts.push(caption);
        if (pressure === 'critical')
            parts.push(_('almost exhausted'));
        else if (pressure === 'warning')
            parts.push(_('running low'));
        if (pace)
            parts.push(pace.text);
        if (shown)
            parts.push(automatic ? _('shown in the top bar, chosen automatically') : _('shown in the top bar'));
        this.accessible_name = parts.join(', ');
    }
}

export class InfoItem extends StaticMenuItem {
    static {
        GObject.registerClass({GTypeName: 'TokenGrillInfoItem'}, this);
    }

    private _label: St.Label;

    constructor(iconName: string | null = null) {
        super('tokengrill-info-item');
        if (iconName)
            this.add_child(new St.Icon({icon_name: iconName, style_class: 'popup-menu-icon', y_align: Clutter.ActorAlign.START}));
        this._label = wrappingLabel('tokengrill-caption', {x_expand: true});
        this.add_child(this._label);
        this.label_actor = this._label;
    }

    setText(text: string | null): void {
        this._label.set_text(text ?? '');
        this.visible = Boolean(text);
    }
}

export class ProviderDetail extends PopupMenu.PopupMenuSection {
    private _extensionPath: string;
    private _actions: ProviderDetailActions;
    private _instance: ProviderInstance | null = null;
    private _identity: IdentityItem;
    private _error: InfoItem;
    private _signIn: PopupMenu.PopupMenuItem;
    private _legend: InfoItem;
    private _limits: WindowItem[] = [];
    private _limitKeys = '';
    private _balance: InfoItem;
    private _automatic: PopupMenu.PopupSwitchMenuItem;
    private _renew: PopupMenu.PopupSwitchMenuItem;
    private _credits: PopupMenu.PopupSubMenuMenuItem;
    private _creditsNone: InfoItem;
    private _history: InfoItem;
    private _items: PopupMenu.PopupBaseMenuItem[];
    private _creditsKey = '';

    constructor(extensionPath: string, actions: ProviderDetailActions) {
        super();
        this._extensionPath = extensionPath;
        this._actions = actions;
        this._identity = new IdentityItem(() => this._withInstance(instance => this._actions.refreshProvider(instance.id)));
        this._error = new InfoItem('dialog-warning-symbolic');
        this._signIn = new PopupMenu.PopupMenuItem(_('Sign In Again in a Terminal'));
        this._signIn.connectObject('activate', () => this._withInstance(instance => this._actions.signIn(instance.id)), this._signIn);
        this._legend = new InfoItem();
        this._balance = new InfoItem();
        this._automatic = new PopupMenu.PopupSwitchMenuItem(_('Pick Automatically'), false);
        this._automatic.connectObject('toggled', (_item: PopupMenu.PopupSwitchMenuItem, state: boolean) =>
            this._withInstance(instance => this._actions.setAutomatic(instance.id, state)), this._automatic);
        this._renew = new PopupMenu.PopupSwitchMenuItem(_('Renew Expired Sign-In'), false);
        this._renew.connectObject('toggled', (_item: PopupMenu.PopupSwitchMenuItem, state: boolean) =>
            this._withInstance(instance => this._actions.setRenewSignIn(instance.id, state)), this._renew);
        this._credits = new PopupMenu.PopupSubMenuMenuItem(_('Reset Credits'), false);
        this._creditsNone = new InfoItem();
        this._history = new InfoItem();
        this._items = [this._identity, this._error, this._signIn, this._legend, this._balance, this._automatic, this._renew, this._credits, this._creditsNone, this._history];
        for (const item of this._items)
            this.addMenuItem(item);
    }

    setDimmed(dimmed: boolean): void {
        this.actor.opacity = dimmed ? DIMMED_OPACITY : 255;
    }

    private _withInstance(callback: (instance: ProviderInstance) => void): void {
        if (this._instance)
            callback(this._instance);
    }

    private _rows(instance: ProviderInstance, snapshot: ProviderSnapshot | null): LimitRow[] {
        const windows = snapshot?.windows ?? [];
        if (windows.length)
            return windows.map(window => ({key: window.key, title: limitName(TRANSLATOR, window), window}));
        return providerMetadata(instance.kind).quotaWindows.map(canonicalWindow => ({
            key: canonicalWindow,
            title: limitName(TRANSLATOR, {id: canonicalWindow, canonicalWindow, label: ''}),
            window: null,
        }));
    }

    private _updateLimits(instance: ProviderInstance, snapshot: ProviderSnapshot | null, runtime: ProviderRuntimeState | null, mode: PanelPercentageMode): void {
        const rows = this._rows(instance, snapshot).slice(0, MAX_LIMIT_ROWS);
        const keys = JSON.stringify(rows.map(row => [row.key, row.title]));
        if (keys !== this._limitKeys) {
            this._limitKeys = keys;
            for (const item of this._limits)
                item.destroy();
            this._limits = rows.map((row, index) => {
                const item = new WindowItem(this._extensionPath, row.title, () => this._withInstance(current => this._actions.toggleLimit(current.id, row.key)));
                this.addMenuItem(item, this._items.indexOf(this._legend) + 1 + index);
                return item;
            });
        }
        const shown = new Set(snapshot?.shownLimits ?? []);
        const now = Date.now();
        rows.forEach((row, index) => {
            const pace = instance.showPace && row.window?.pace ? paceLine(TRANSLATOR, row.window.pace, clockLabel) : null;
            const caption = windowCaption(TRANSLATOR, row.window, dateTimeLabel, now, snapshot, runtime);
            this._limits[index]!.update(row.window, caption, mode, shown.has(row.key), instance.topBar.automatic, pace);
        });
        this._legend.setText(isShown(instance)
            ? _('Checked limits are shown in the top bar')
            : _('Not shown in the top bar. Check a limit to show it.'));
        this._automatic.visible = rows.length > 0;
        this._automatic.setToggleState(instance.topBar.automatic);
    }

    update(
        instance: ProviderInstance | null,
        snapshot: ProviderSnapshot | null,
        mode: PanelPercentageMode,
        runtime: ProviderRuntimeState | null
    ): void {
        this._instance = instance;
        if (!instance) {
            for (const item of [...this._items, ...this._limits])
                item.visible = false;
            return;
        }
        for (const item of this._limits)
            item.visible = true;
        const metadata = providerMetadata(instance.kind);
        this._identity.visible = true;
        this._identity.setMark(providerMark(this._extensionPath, instance, 28));
        const subtitle: string[] = [];
        for (const part of [metadata.label, snapshot?.account, snapshot?.plan]) {
            if (part && !subtitle.some(existing => existing.toLowerCase() === part.toLowerCase()))
                subtitle.push(part);
        }
        if (instance.app === 'opencode')
            subtitle.push(_('via OpenCode'));
        this._identity.setText(instance.displayName, subtitle.join(' - '), refreshStatusText(TRANSLATOR, snapshot, runtime, clockLabel));
        this._identity.setBusy(runtime !== null && runtime.phase !== 'idle');

        this._error.setText(errorText(TRANSLATOR, snapshot, instance));
        this._signIn.visible = snapshot?.errorInfo?.recovery === 'reauthenticate' && snapshot.signIn !== null;
        this._renew.visible = canRenewSignIn(instance);
        this._renew.setToggleState(instance.renewSignIn);
        this._updateLimits(instance, snapshot, runtime, mode);
        const balance = snapshot?.balance ?? null;
        this._balance.setText(balance ? formatText(_('%s left - prepaid balance'), formatMoney(balance, 2)) : null);

        this._updateCredits(snapshot?.resetCredits ?? null);
        this._history.setText(snapshot ? historySummary(TRANSLATOR, snapshot.history) : null);
    }

    private _updateCredits(summary: LimitResetCreditSummary | null): void {
        const reported = summary?.availableCount ?? 0;
        const count = Number.isSafeInteger(reported) && reported > 0 ? reported : 0;
        this._credits.visible = summary !== null && count > 0;
        this._creditsNone.setText(summary?.availableCount === 0 ? _('Reset credits: none available') : null);
        if (!summary || count === 0) {
            this._credits.menu.close();
            return;
        }
        this._credits.label.set_text(summary.stale
            ? ngettext('Reset Credits - %d Available (Cached)', 'Reset Credits - %d Available (Cached)', count).format(count)
            : ngettext('Reset Credits - %d Available', 'Reset Credits - %d Available', count).format(count));
        this._credits.accessible_name = this._credits.label.text;
        const credits = summary.credits.slice(0, MAX_CREDIT_ROWS).map(credit => creditExpiryText(TRANSLATOR, credit, dateTimeLabel));
        const key = JSON.stringify([count, summary.stale, summary.fetchedAt, credits]);
        if (key === this._creditsKey)
            return;
        this._creditsKey = key;
        this._credits.menu.removeAll();
        if (credits.length < count) {
            const note = new InfoItem();
            if (credits.length)
                note.setText(ngettext('%d of %d expiry date supplied by the provider', '%d of %d expiry dates supplied by the provider', count).format(credits.length, count));
            else
                note.setText(ngettext('%d usage-limit reset available', '%d usage-limit resets available', count).format(count));
            this._credits.menu.addMenuItem(note);
        }
        for (const text of credits) {
            const row = new InfoItem();
            row.setText(text);
            this._credits.menu.addMenuItem(row);
        }
    }
}
