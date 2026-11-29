import GLib from 'gi://GLib';

import {expandPath} from './paths.js';
import type {AccountApp, ProviderInstance} from './types.js';

type LoginApp = 'codex-cli' | 'claude-code' | 'github-cli' | 'kiro-cli' | 'cursor-agent' | 'opencode' | 'copilot-cli' | 'kimi-cli';

interface LoginCommand {
    argv: string[];
    homeVariable: string | null;
    inSession: boolean;
}

const COMMANDS: Record<LoginApp, LoginCommand> = {
    'codex-cli': {argv: ['codex', 'login'], homeVariable: 'CODEX_HOME', inSession: false},
    'claude-code': {argv: ['claude', 'auth', 'login'], homeVariable: 'CLAUDE_CONFIG_DIR', inSession: false},
    'github-cli': {argv: ['gh', 'auth', 'login'], homeVariable: 'GH_CONFIG_DIR', inSession: false},
    'kiro-cli': {argv: ['kiro-cli', 'login'], homeVariable: null, inSession: false},
    'cursor-agent': {argv: ['agent', 'login'], homeVariable: null, inSession: false},
    opencode: {argv: ['opencode', 'auth', 'login'], homeVariable: null, inSession: false},
    'copilot-cli': {argv: ['copilot'], homeVariable: null, inSession: true},
    'kimi-cli': {argv: ['kimi', 'login'], homeVariable: 'KIMI_CODE_HOME', inSession: false},
};

export function canRenewSignIn(provider: ProviderInstance): boolean {
    return (provider.kind === 'claude' && provider.app === 'claude-code') ||
        (provider.kind === 'codex' && provider.app === 'codex-cli') ||
        (provider.kind === 'antigravity' && provider.app === 'antigravity') ||
        (provider.kind === 'kiro' && provider.app === 'kiro-cli');
}

export function hasLoginCommand(app: AccountApp): app is LoginApp {
    return Object.hasOwn(COMMANDS, app);
}

export function loginCommand(app: LoginApp): string {
    return COMMANDS[app].argv.join(' ');
}

interface SignInCommand {
    argv: string[];
    login: string;
    home: {variable: string; path: string} | null;
}

export function execLine(argv: string[]): string {
    return argv.map(arg => GLib.shell_quote(arg).replaceAll('%', '%%')).join(' ');
}

export function signInCommand(instance: Pick<ProviderInstance, 'app' | 'accountHome'>, homeIsDefault: boolean): SignInCommand | null {
    if (!hasLoginCommand(instance.app))
        return null;
    const command = COMMANDS[instance.app];
    if (command.inSession)
        return null;
    const login = loginCommand(instance.app);
    if (homeIsDefault)
        return {argv: command.argv, login, home: null};
    if (!command.homeVariable)
        return null;
    const home = expandPath(instance.accountHome);
    return {argv: ['env', `${command.homeVariable}=${home}`, ...command.argv], login, home: {variable: command.homeVariable, path: home}};
}
