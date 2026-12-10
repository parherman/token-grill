import test from 'node:test';
import assert from 'node:assert/strict';
import {UNTRANSLATED} from './untranslated.mjs';
import {errorText} from '../../build/tests/popup-model.mjs';
import {canRenewSignIn, hasLoginCommand} from '../../build/tests/provider-metadata.mjs';

// The service sends the login it opens in a terminal, and the home it points the CLI at.
test('the hint names the variable for an account in another home', () => {
    const errorInfo = {code: 'auth-missing', messageId: 'codex.auth-missing', params: {}, recovery: 'reauthenticate'};
    const signIn = {login: 'codex login', home: {variable: 'CODEX_HOME', path: '/home/test/.codex-work'}};
    assert.match(errorText(UNTRANSLATED, {errorInfo, signIn}, {kind: 'codex', app: 'codex-cli'}),
        /^Codex is not signed in\. Run codex login with CODEX_HOME set to .*\.codex-work\.$/);
    assert.equal(errorText(UNTRANSLATED, {errorInfo, signIn: {login: 'codex login', home: null}}, {kind: 'codex', app: 'codex-cli'}),
        'Codex is not signed in. Run codex login.');
});

test('an app name from the bus that is a member of every object has no login', () => {
    for (const app of ['constructor', 'toString', '__proto__', 'hasOwnProperty'])
        assert.equal(hasLoginCommand(app), false, app);
});

test('copilot signs in inside its own session, so it gets a hint', () => {
    const errorInfo = {code: 'auth-expired', messageId: 'copilot.token-expired', params: {}, recovery: 'reauthenticate'};
    assert.match(errorText(UNTRANSLATED, {errorInfo, signIn: null}, {kind: 'copilot', app: 'copilot-cli'}),
        / Run copilot and sign in with \/login\.$/);
    assert.match(errorText(UNTRANSLATED, {errorInfo, signIn: null}, {kind: 'cursor', app: 'cursor-agent'}),
        / Run agent login\.$/);
    // Kimi Code signs in outside its session too, with the device-code flow of kimi login.
    const kimi = {code: 'auth-expired', messageId: 'kimi.auth-expired', params: {}, recovery: 'reauthenticate'};
    assert.equal(errorText(UNTRANSLATED, {errorInfo: kimi, signIn: {login: 'kimi login', home: null}}, {kind: 'kimi', app: 'kimi-cli'}),
        'The Kimi Code sign-in has expired. Run kimi login.');
});

test('the hints take each login command from the login table', async () => {
    const {readFile} = await import('node:fs/promises');
    const read = path => readFile(new URL(`../../${path}`, import.meta.url), 'utf8');
    const [model, dialog] = await Promise.all([read('src/core/popupModel.ts'), read('src/prefs/addAccountDialog.ts')]);
    for (const command of ['codex login', 'claude auth login', 'kiro-cli login', 'kimi login', 'gh auth login', 'opencode auth login', 'agent login', 'Run copilot', '\'copilot\', \'/login\''])
        assert.ok(!model.includes(command) && !dialog.includes(command), command);
});

// The service starts only these CLIs to renew a sign-in; other apps, OpenCode among them, get no switch.
test('only Claude Code, the Codex CLI, agy and kiro-cli accounts can renew an expired sign-in', () => {
    assert.equal(canRenewSignIn({kind: 'claude', app: 'claude-code'}), true);
    assert.equal(canRenewSignIn({kind: 'codex', app: 'codex-cli'}), true);
    assert.equal(canRenewSignIn({kind: 'antigravity', app: 'antigravity'}), true);
    assert.equal(canRenewSignIn({kind: 'claude', app: 'opencode'}), false);
    assert.equal(canRenewSignIn({kind: 'codex', app: 'opencode'}), false);
    assert.equal(canRenewSignIn({kind: 'kiro', app: 'kiro-cli'}), true);
    assert.equal(canRenewSignIn({kind: 'kiro', app: 'opencode'}), false);
    assert.equal(canRenewSignIn({kind: 'cursor', app: 'cursor-agent'}), false);
});
