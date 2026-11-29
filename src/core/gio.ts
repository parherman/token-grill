import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

Gio._promisify(Gio.DBusProxy.prototype, 'call', 'call_finish');

function isIoError(error: unknown, code: number): boolean {
    return error instanceof GLib.Error && error.matches(Gio.IOErrorEnum, code);
}

export function isCancellation(error: unknown): boolean {
    return isIoError(error, Gio.IOErrorEnum.CANCELLED);
}
