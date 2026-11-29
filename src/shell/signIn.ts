import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {gettext as _} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {execLine} from '../core/signIn.js';

export function openSignIn(argv: string[]): void {
    try {
        const app = Gio.AppInfo.create_from_commandline(execLine(argv), null, Gio.AppInfoCreateFlags.NEEDS_TERMINAL);
        app.launch([], global.create_app_launch_context(0, -1));
    } catch (error) {
        if (!(error instanceof GLib.Error))
            throw error;
        Main.notifyError(_('Token Grill Could Not Open a Terminal'), error.message);
    }
}
