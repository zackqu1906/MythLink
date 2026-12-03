import json
from pathlib import Path
import plistlib
import subprocess

import pytest

from proximic_ring.voice.ime import input_method_install as module


def bundle(path, identifier, marker, version=("1.0.0", "1")):
    (path / 'Contents/MacOS').mkdir(parents=True)
    with (path / 'Contents/Info.plist').open('wb') as stream:
        plistlib.dump({'CFBundleIdentifier': identifier, 'CFBundleShortVersionString': version[0],
                      'CFBundleVersion': version[1]}, stream)
    executable = path / 'Contents/MacOS/ProxiMicInput'
    executable.write_text(marker)
    executable.chmod(0o755)
    (path / 'marker').write_text(marker)


@pytest.fixture
def installer(tmp_path, monkeypatch):
    payload = tmp_path / 'App with spaces.app/Contents/Helpers'
    payload.mkdir(parents=True)
    helper = payload / 'InputMethodAdmin'
    helper.write_text('helper')
    helper.chmod(0o755)
    bundle(payload / 'ProxiMicInput.app', module.BUNDLE_ID, 'new')
    home = tmp_path / 'user'
    home.mkdir()
    monkeypatch.setattr(module.Path, 'home', classmethod(lambda cls: home))
    monkeypatch.setattr(module.sys, 'platform', 'darwin')
    monkeypatch.setattr(module, '_ENABLE_DELAYS', (0, 0, 0))
    value = module.InputMethodInstaller(payload)
    value.system_destination = tmp_path / 'system/Input Methods/ProxiMicInput.app'
    state = {'selected': False, 'enabled': True, 'fail': '', 'running': '', 'ps': ''}
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        code, output, error = 0, '', ''
        if args[0] == str(helper):
            if args[1] == state['fail']:
                code, error = 1, 'test registration failure'
            elif args[1] == 'prepare-update':
                state['selected'] = False
                output = json.dumps({'update_handoff': {
                    'originalSource': module.BUNDLE_ID + '.dictation',
                    'temporarySource': 'com.apple.keylayout.ABC', 'pid': 123, 'bundle': 'test.app'}})
            elif args[1] == 'restore-after-update':
                restored = not state.get('changed_context', False)
                state['selected'] = restored
                state['restored_marker'] = (value.destination / 'marker').read_text()
                output = json.dumps({'input_source_restored': restored})
            elif args[1] == 'status':
                output = json.dumps({'installed': value.destination.exists(),
                    'sources': state.get('sources', [{
                        'id': module.BUNDLE_ID + '.dictation',
                        'selected': state['selected'], 'enabled': state['enabled'],
                        'selectable': state['enabled']}])})
        elif args[0] == '/usr/bin/pgrep':
            code, output = (0, state['running']) if state['running'] else (1, '')
        elif args[0] == '/bin/ps':
            output = state['ps'] if args[-1] == 'uid=,command=' else state['running']
        elif args[0] == '/usr/bin/codesign' and state['fail'] == 'signature':
            code, error = 1, 'invalid signature'
        return subprocess.CompletedProcess(args, code, output, error)

    monkeypatch.setattr(module.subprocess, 'run', run)
    return value, state, calls


def test_unrelated_existing_bundle_is_never_overwritten(installer):
    value, _, calls = installer
    bundle(value.destination, 'other.product', 'keep')
    with pytest.raises(RuntimeError, match='不会覆盖'):
        value.install()
    assert (value.destination / 'marker').read_text() == 'keep'
    assert not any(c[-1] == 'register' for c in calls)


@pytest.mark.posix_only
def test_selected_input_source_is_released_before_stop_and_restored_after_install(installer, monkeypatch):
    value, state, calls = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state['selected'] = True
    state['running'] = '42'
    state['ps'] = f'{module.os.getuid()} {value.destination}/Contents/MacOS/ProxiMicInput'
    def kill(pid, sig):
        assert not state['selected']
        assert (value.destination / 'marker').read_text() == 'previous'
        state['running'] = ''
    monkeypatch.setattr(module.os, 'kill', kill)
    result = value.install()
    assert result['input_source_restored'] and state['selected']
    assert state['restored_marker'] == 'new'
    commands = [call[1] for call in calls if call[0] == str(value.helper)]
    assert commands.index('prepare-update') < commands.index('register') < commands.index('restore-after-update')
    assert not list(value.destination.parent.glob('.ProxiMic-install-*'))


def test_temporary_switch_failure_leaves_old_bundle_and_process_untouched(installer):
    value, state, calls = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state.update(selected=True, fail='prepare-update')
    with pytest.raises(RuntimeError):
        value.install()
    assert state['selected'] and (value.destination / 'marker').read_text() == 'previous'
    assert not any(c[0] == '/usr/bin/pgrep' for c in calls)


def test_update_failure_restores_old_bundle_then_original_selection(installer):
    value, state, _ = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state.update(selected=True, fail='enable')
    with pytest.raises(RuntimeError, match='registration failure'):
        value.install()
    assert state['selected'] and state['restored_marker'] == 'previous'


@pytest.mark.parametrize('changed,fail', [(True, ''), (False, 'restore-after-update')])
def test_restore_skip_or_failure_does_not_undo_successful_update(installer, changed, fail):
    value, state, _ = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state.update(selected=True, changed_context=changed, fail=fail)
    result = value.install()
    assert result['installed'] and result['input_source_switched']
    assert not result['input_source_restored']
    assert bool(result.get('input_source_restore_error')) == bool(fail)
    assert (value.destination / 'marker').read_text() == 'new'


def test_user_reselecting_during_update_prevents_bundle_replacement(installer, monkeypatch):
    value, state, _ = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state['selected'] = True
    def reselect():
        state.update(selected=True, changed_context=True)
    monkeypatch.setattr(value, '_stop_inactive_component', reselect)
    with pytest.raises(RuntimeError, match='切回'):
        value.install()
    assert (value.destination / 'marker').read_text() == 'previous'


def test_staged_signature_failure_never_switches_input_source(installer, monkeypatch):
    value, state, calls = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state['selected'] = True
    original_run = value._run
    def run(args, **kwargs):
        if args[0] == '/usr/bin/codesign' and '.ProxiMic-install-' in args[-1]:
            raise RuntimeError('staged signature failed')
        return original_run(args, **kwargs)
    monkeypatch.setattr(value, '_run', run)
    with pytest.raises(RuntimeError, match='staged signature'):
        value.install()
    assert state['selected']
    assert (value.destination / 'marker').read_text() == 'previous'
    assert not any(c[1] == 'prepare-update' for c in calls)


@pytest.mark.parametrize('response', ['{}', 'null', '{"update_handoff": {}}', 'invalid json'])
def test_invalid_handoff_never_stops_or_replaces_the_old_component(installer, monkeypatch, response):
    value, state, calls = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state['selected'] = True
    original_run = value._run
    def run(args, **kwargs):
        if args[1] == 'prepare-update':
            return subprocess.CompletedProcess(args, 0, response, '')
        return original_run(args, **kwargs)
    monkeypatch.setattr(value, '_run', run)
    with pytest.raises((RuntimeError, ValueError)):
        value.install()
    assert (value.destination / 'marker').read_text() == 'previous'
    assert not any(c[0] == '/usr/bin/pgrep' for c in calls)


def test_stop_failure_restores_selection_without_replacing_the_bundle(installer, monkeypatch):
    value, state, _ = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state['selected'] = True
    def stop():
        raise RuntimeError('old component did not stop')
    monkeypatch.setattr(value, '_stop_inactive_component', stop)
    with pytest.raises(RuntimeError, match='did not stop'):
        value.install()
    assert state['selected'] and state['restored_marker'] == 'previous'


def test_rollback_and_restore_failure_report_both_without_losing_old_bundle(installer, monkeypatch):
    value, state, _ = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state.update(selected=True, fail='restore-after-update')
    def stop():
        raise RuntimeError('old component did not stop')
    monkeypatch.setattr(value, '_stop_inactive_component', stop)
    with pytest.raises(RuntimeError, match='did not stop；未能恢复输入法选择'):
        value.install()
    assert (value.destination / 'marker').read_text() == 'previous'


def test_uninstall_still_requires_switching_away(installer):
    value, state, calls = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state['selected'] = True
    with pytest.raises(RuntimeError, match='切回'):
        value.uninstall()
    assert not any(c[1] == 'prepare-update' for c in calls)
    assert (value.destination / 'marker').read_text() == 'previous'


def test_failed_registration_restores_previous_product(installer):
    value, state, _ = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state['fail'] = 'enable'
    with pytest.raises(RuntimeError, match='registration failure'):
        value.install()
    assert (value.destination / 'marker').read_text() == 'previous'
    assert not list(value.destination.parent.glob('.ProxiMic-install-*'))


def test_failed_fresh_install_does_not_leave_partial_bundle(installer):
    value, state, _ = installer
    state['fail'] = 'register'
    with pytest.raises(RuntimeError):
        value.install()
    assert not value.destination.exists()
    assert not list(value.destination.parent.glob('.ProxiMic-install-*'))


def test_success_installs_enables_but_never_selects(installer):
    value, _, calls = installer
    assert value.install()['installed']
    assert (value.destination / 'marker').read_text() == 'new'
    assert not list(value.destination.parent.glob('.ProxiMic-install-*'))
    commands = [call[-1] for call in calls]
    assert 'register' in commands and 'enable' in commands
    assert 'select' not in commands and 'prepare-update' not in commands
    assert not any(c[1] == 'restore-after-update' for c in calls)


def test_incomplete_payload_cannot_report_success(installer):
    value, _, calls = installer
    (value.source / 'Contents/MacOS/ProxiMicInput').unlink()
    with pytest.raises(RuntimeError, match='缺少'):
        value.install()
    assert calls == []


def test_invalid_signature_leaves_installed_bundle_untouched(installer):
    value, state, _ = installer
    bundle(value.destination, module.BUNDLE_ID, 'previous')
    state['fail'] = 'signature'
    with pytest.raises(RuntimeError, match='signature'):
        value.install()
    assert (value.destination / 'marker').read_text() == 'previous'


def test_fresh_install_survives_login_session_that_cannot_enable_the_mode(installer):
    value, state, _ = installer
    state['enabled'] = False
    result = value.install()
    assert result['installed'] and result['activation_pending']
    assert (value.destination / 'marker').read_text() == 'new'
    version = value.version_status()
    pending = value.activation_status(version)
    assert not pending['current'] and '注销' in pending['detail']
    state['enabled'] = True
    assert value.activation_status(version)['current']


def test_delayed_mode_is_retried_without_copying_or_registering_again(installer, monkeypatch):
    value, state, calls = installer
    original_run = value._run
    def run(args, **kwargs):
        if args[1] == 'enable' and not any(call[1] == 'enable' for call in calls):
            calls.append(args)
            state['enabled'] = False
            return subprocess.CompletedProcess(args, module.ENABLE_PENDING, '', 'waiting for login session')
        if args[1] == 'enable':
            state['enabled'] = True
        return original_run(args, **kwargs)
    monkeypatch.setattr(value, '_run', run)
    result = value.install()
    assert result['installed'] and not result.get('activation_pending')
    assert sum(call[1] == 'enable' for call in calls) == 2
    assert sum(call[1] == 'register' for call in calls) == 1


@pytest.mark.parametrize('mode', [None, {'enabled': False, 'selectable': False},
                                 {'enabled': True, 'selectable': False},
                                 {'enabled': True}])
@pytest.mark.parametrize('existing', [False, True])
def test_enabled_parent_does_not_prove_dictation_is_available(installer, mode, existing):
    value, state, _ = installer
    if existing:
        bundle(value.destination, module.BUNDLE_ID, 'previous')
    state['sources'] = [{'id': module.BUNDLE_ID, 'enabled': True,
                         'selected': False, 'selectable': False}]
    if mode is not None:
        state['sources'].append({'id': module.BUNDLE_ID + '.dictation',
                                 'selected': False, **mode})
    if existing:
        with pytest.raises(RuntimeError, match='尚未确认'):
            value.install()
        assert (value.destination / 'marker').read_text() == 'previous'
    else:
        assert value.install()['activation_pending']
        assert (value.destination / 'marker').read_text() == 'new'


def test_another_selectable_mode_does_not_prove_dictation_is_available(installer):
    value, state, _ = installer
    state['sources'] = [{'id': module.BUNDLE_ID + '.other', 'enabled': True,
                         'selected': False, 'selectable': True}]
    assert value.install()['activation_pending']
    assert not value.activation_status(value.version_status())['current']


@pytest.mark.posix_only
def test_only_our_inactive_current_user_process_can_be_stopped(installer, monkeypatch):
    value, state, _ = installer
    state['running'] = '42'
    state['ps'] = f'{module.os.getuid()} {value.destination}/Contents/MacOS/ProxiMicInput'
    stopped = []
    def kill(pid, sig):
        stopped.append(pid)
        state['running'] = ''
    monkeypatch.setattr(module.os, 'kill', kill)
    value.install()
    assert stopped == [42]


@pytest.mark.posix_only
def test_different_executable_is_not_stopped(installer, monkeypatch):
    value, state, _ = installer
    state['running'] = '42'
    state['ps'] = f'{module.os.getuid()} /another/ProxiMicInput'
    monkeypatch.setattr(module.os, 'kill', lambda *_: pytest.fail('must not stop a different app'))
    with pytest.raises(RuntimeError, match='另一份'):
        value.install()
    assert not value.destination.exists()


def test_frozen_payload_is_located_inside_relocated_app_without_source_tree(tmp_path, monkeypatch):
    app = tmp_path / 'Another Mac/Mythlink.app'
    monkeypatch.setattr(module.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(module.sys, 'executable', str(app / 'Contents/MacOS/Mythlink'))
    assert module.payload_directory() == app / 'Contents/Helpers'


def test_source_entrypoint_uses_shared_installer(monkeypatch):
    monkeypatch.setattr(module.InputMethodInstaller, 'verify_payload', lambda _: None)
    assert module.main(['verify']) == 0


@pytest.mark.parametrize("installed,bundled,expected", [
    (("1.9.0", "20"), ("1.10.0", "1"), "outdated"),
    (("1.0.0", "9"), ("1.0.0", "10"), "outdated"),
    (("1.0.0", "1"), ("1.0.0", "1"), "current"),
    (("1.0", "1.0"), ("1.0.0", "1"), "current"),
    (("2.0.0", "1"), ("1.10.0", "20"), "newer"),
    (("1.0.0", "10"), ("1.0.0", "9"), "newer"),
    (("bad", "1"), ("1.0.0", "1"), "unknown"),
    (("1.0.0", "1"), ("1.0.0", ""), "unknown"),
])
def test_version_status_compares_numeric_release_and_build_without_native_calls(installer, installed, bundled, expected):
    value, _, calls = installer
    bundle(value.destination, module.BUNDLE_ID, 'installed', installed)
    source_plist = value.source / 'Contents/Info.plist'
    info = plistlib.loads(source_plist.read_bytes())
    info.update(CFBundleShortVersionString=bundled[0], CFBundleVersion=bundled[1])
    source_plist.write_bytes(plistlib.dumps(info))
    result = value.version_status()
    assert result['state'] == expected
    assert result['current'] == (expected in {'current', 'newer'})
    assert calls == []


def test_missing_or_unreadable_version_never_claims_current(installer):
    value, _, calls = installer
    assert value.version_status()['state'] == 'not_installed'
    assert '尚未安装' in value.version_status()['detail']
    bundle(value.destination, module.BUNDLE_ID, 'installed')
    plist = value.destination / 'Contents/Info.plist'
    for content in (b'not a plist', b'<?xml version="1.0"?><plist><dict>',
                    plistlib.dumps({'CFBundleIdentifier': module.BUNDLE_ID})):
        plist.write_bytes(content)
        assert value.version_status()['state'] == 'unknown'
        assert not value.version_status()['current']
    assert calls == []


def test_version_check_uses_user_bundle_before_system_fallback(installer):
    value, _, calls = installer
    bundle(value.system_destination, module.BUNDLE_ID, 'system', ('2.0.0', '1'))
    assert value.version_status()['state'] == 'newer'
    bundle(value.destination, module.BUNDLE_ID, 'user', ('0.9.0', '1'))
    assert value.version_status()['state'] == 'outdated'
    assert calls == []


def test_missing_payload_or_executable_cannot_report_current(installer):
    value, _, calls = installer
    bundle(value.destination, module.BUNDLE_ID, 'installed')
    (value.source / 'Contents/Info.plist').unlink()
    assert value.version_status()['state'] == 'unknown'
    (value.destination / 'Contents/MacOS/ProxiMicInput').unlink()
    assert value.version_status()['state'] == 'unknown'
    assert calls == []


def stamp(path, **values):
    plist = path / 'Contents/Info.plist'
    info = plistlib.loads(plist.read_bytes())
    info.update(values)
    plist.write_bytes(plistlib.dumps(info))


@pytest.fixture
def development_installer(installer, tmp_path, monkeypatch):
    value, state, calls = installer
    root = tmp_path / 'checkout'
    for name in ('native/ProxiMicInput/Info.plist', 'scripts/build-input-method.sh',
                 'scripts/InputMethodAdmin.swift', 'scripts/InputSourceSelection.swift',
                 'tools/build_input_method.py', 'src/proximic_ring/voice/ime/component_fingerprint.py',
                 'packaging/macos-target.txt', 'packaging/icons/mythlink.icns',
                 'native/ProxiMicInput/Sources/ActionPanel.swift',
                 'native/ProxiMicInput/Resources/VoiceHud/gesture-tap.svg'):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    monkeypatch.setattr(value, '_development_root', lambda: root)
    bundle(value.destination, module.BUNDLE_ID, 'installed')
    stamp(value.source, **{module.SOURCE_FINGERPRINT_KEY: module.source_fingerprint(root)})
    return value, state, calls, root


@pytest.mark.parametrize('change', ['source', 'artwork', 'helper', 'added', 'removed', 'legacy'])
def test_unbuilt_component_edits_never_claim_current(development_installer, change):
    value, _, calls, root = development_installer
    assert value.version_status()['state'] == 'current'
    paths = {
        'source': 'native/ProxiMicInput/Sources/ActionPanel.swift',
        'artwork': 'native/ProxiMicInput/Resources/VoiceHud/gesture-tap.svg',
        'helper': 'scripts/InputMethodAdmin.swift',
        'added': 'native/ProxiMicInput/Resources/VoiceHud/new.svg',
    }
    if change == 'removed':
        (root / paths['artwork']).unlink()
    elif change == 'legacy':
        stamp(value.source, **{module.SOURCE_FINGERPRINT_KEY: ''})
    else:
        (root / paths[change]).write_text('changed')
    result = value.version_status()
    assert result['state'] == 'needs_build' and not result['current']
    assert '先构建再安装' in result['detail']
    assert calls == []


def test_host_edits_do_not_invalidate_component(development_installer):
    value, _, _, root = development_installer
    (root / 'src/app.py').write_text('new host UI')
    assert value.version_status()['state'] == 'current'


def test_development_update_builds_before_replacing_installed_component(development_installer, monkeypatch):
    value, _, calls, root = development_installer
    (root / 'native/ProxiMicInput/Sources/ActionPanel.swift').write_text('new HUD')
    run = module.subprocess.run
    builds = []
    def compile_first(args, **kwargs):
        if args[0] == module.sys.executable:
            assert (value.destination / 'marker').read_text() == 'installed'
            assert calls == []
            builds.append(args)
            stamp(value.source, **{module.SOURCE_FINGERPRINT_KEY: module.source_fingerprint(root)})
            return subprocess.CompletedProcess(args, 0, '', '')
        return run(args, **kwargs)
    monkeypatch.setattr(module.subprocess, 'run', compile_first)
    value.install()
    assert builds == [[module.sys.executable, str(root / 'tools/build_input_method.py')]]
    assert (value.destination / 'marker').read_text() == 'new'
    assert value.version_status()['current']


@pytest.mark.parametrize('failure', ['build', 'stale_after_build'])
def test_failed_development_build_preserves_installed_component(development_installer, monkeypatch, failure):
    value, _, calls, root = development_installer
    (root / 'native/ProxiMicInput/Sources/ActionPanel.swift').write_text('new HUD')
    monkeypatch.setattr(module.subprocess, 'run', lambda args, **kwargs:
        subprocess.CompletedProcess(args, 1 if failure == 'build' else 0, '', 'fixture build error'))
    with pytest.raises(RuntimeError, match='已安装组件保持不变'):
        value.install()
    assert (value.destination / 'marker').read_text() == 'installed'
    assert calls == []


def test_matching_versions_with_different_content_require_update(installer):
    value, _, _ = installer
    bundle(value.destination, module.BUNDLE_ID, 'installed')
    stamp(value.source, MythlinkInputMethodFingerprint='new')
    stamp(value.destination, MythlinkInputMethodFingerprint='old')
    assert value.version_status()['state'] == 'outdated'
    stamp(value.destination, MythlinkInputMethodFingerprint='new')
    assert value.version_status()['current']


def test_only_installed_rime_keyboard_settings_open_the_native_helper(installer):
    value, _, calls = installer
    bundle(value.destination, module.BUNDLE_ID, 'voice-only')
    with pytest.raises(RuntimeError, match='没有键盘设置'):
        value.open_keyboard_settings()
    assert not calls

    stamp(value.destination, MythlinkRimeKeyboardSettings=True)
    assert not value.keyboard_settings_available
    dictionary = value.destination / 'Contents/Resources/Rime/default.yaml'
    dictionary.parent.mkdir(parents=True)
    dictionary.write_text('fixture')
    assert value.keyboard_settings_available
    value.open_keyboard_settings()
    assert calls == [[str(value.helper), 'keyboard-settings']]


def test_development_detection_never_rebuilds_frozen_payload(tmp_path, monkeypatch):
    root = tmp_path / 'checkout'
    info = root / 'native/ProxiMicInput/Info.plist'
    info.parent.mkdir(parents=True)
    info.write_text('fixture')
    value = module.InputMethodInstaller(root / '.build/input-method')
    assert value._development_root() == root
    monkeypatch.setattr(module.sys, 'frozen', True, raising=False)
    assert value._development_root() is None


@pytest.mark.parametrize("sources,expected", [
    ([], "IME-SOURCE-ABSENT"),
    ([{"id": module.BUNDLE_ID, "enabled": True}], "IME-MODE-MISSING"),
    ([{"id": module.BUNDLE_ID, "enabled": False}], "IME-PARENT-DISABLED"),
    ([{"id": module.BUNDLE_ID + ".dictation", "enabled": False}], "IME-MODE-DISABLED"),
    ([{"id": module.BUNDLE_ID + ".dictation", "enabled": True, "in_enabled_list": False}],
     "IME-MODE-NOT-LISTED"),
    ([{"id": module.BUNDLE_ID + ".dictation", "enabled": True, "selectable": False}],
     "IME-MODE-UNAVAILABLE"),
])
def test_copied_component_records_the_observed_tis_state(installer, sources, expected):
    value, state, _ = installer
    state["sources"] = sources
    result = value.install()
    assert result["activation_pending"] and result["code"] == expected
    report = value.diagnostic
    assert report["code"] == expected and report["outcome"] == "pending"
    assert report["user_before"]["present"] is False
    checks = [event["snapshot"] for event in report["events"]
              if event["stage"] == "IME-ENABLE" and event["command"] == "status"]
    assert len(checks) == len(module._ENABLE_DELAYS)
    assert checks[-1] == {"installed": True, "sources": sources}
    assert expected in value.activation_status(value.version_status())["detail"]


def test_null_tis_list_is_distinct_from_successful_empty_list(installer, monkeypatch):
    value, _, _ = installer
    monkeypatch.setattr(value, "status", lambda: {"installed": True, "installed_list_readable": False,
                                                  "sources": []})
    check = value.activation_status({"detail": "test"})
    assert check["state"] == "activation_unknown" and check["code"] == "IME-STATUS"


def test_selected_but_unselectable_source_is_reported_as_inconsistent(installer, monkeypatch):
    value, _, _ = installer
    monkeypatch.setattr(value, "status", lambda: {"installed": True, "sources": [
        {"id": module.BUNDLE_ID, "enabled": False},
        {"id": module.BUNDLE_ID + ".dictation", "enabled": True, "selected": True,
         "in_enabled_list": True, "selectable": False}]})
    check = value.activation_status({"detail": "test"})
    assert check["code"] == "IME-STATE-CONFLICT"
    assert check["snapshot"]["sources"][0]["enabled"] is False


def test_register_error_keeps_native_osstatus_and_evidence_before_rollback(installer, monkeypatch, caplog):
    value, state, _ = installer
    original = module.subprocess.run
    state["sources"] = []
    native = {"api": "TISRegisterInputSource", "os_status": -50}
    def run(args, **kwargs):
        if args == [str(value.helper), "register"]:
            return subprocess.CompletedProcess(args, 1, json.dumps({"tis_calls": [native]}), "注册失败：-50")
        return original(args, **kwargs)
    monkeypatch.setattr(module.subprocess, "run", run)
    with caplog.at_level("INFO", logger=module.__name__), pytest.raises(module.InstallFailure, match="IME-REGISTER"):
        value.install()
    report = value.diagnostic
    assert report["outcome"] == "failed" and report["code"] == "IME-REGISTER"
    command = next(event for event in report["events"] if event["command"] == "register")
    assert command["exit_code"] == 1 and command["tis_calls"] == [native]
    assert report["rollback"] == {"before": {"installed": True, "sources": []}, "bundle": "new_removed"}
    assert not value.destination.exists()
    assert "[INPUT_METHOD_INSTALL_REPORT]" in caplog.text
    assert json.dumps(report, ensure_ascii=False) in caplog.text


def test_rollback_probe_failure_does_not_replace_install_failure(installer, monkeypatch):
    value, state, _ = installer
    state["fail"] = "register"
    original = value.status
    def status():
        if value._stage == "before_rollback":
            raise TimeoutError("read timeout")
        return original()
    monkeypatch.setattr(value, "status", status)
    with pytest.raises(module.InstallFailure, match="IME-REGISTER"):
        value.install()
    assert value.diagnostic["rollback"]["probe_error"] == "read timeout"


@pytest.mark.parametrize("failure,code", [("signature", "IME-SIGN-BUNDLE"), ("register", "IME-REGISTER"),
                                          ("enable", "IME-ENABLE"), ("status", "IME-STATUS")])
def test_install_failure_stage_is_reported_in_ui_message_and_record(installer, failure, code):
    value, state, _ = installer
    state["fail"] = failure
    with pytest.raises(module.InstallFailure, match=code):
        value.install()
    assert value.diagnostic["code"] == code


def test_failed_file_restoration_reports_both_errors_and_retains_backup(installer, monkeypatch):
    value, state, _ = installer
    bundle(value.destination, module.BUNDLE_ID, "previous")
    state["fail"] = "register"
    replace = module.os.replace
    def fail_restore(source, target):
        if Path(source).name == "previous.app":
            raise PermissionError("restore permission denied")
        return replace(source, target)
    monkeypatch.setattr(module.os, "replace", fail_restore)
    with pytest.raises(module.InstallFailure, match="IME-REGISTER.*IME-ROLLBACK"):
        value.install()
    report = value.diagnostic
    assert report["code"] == "IME-REGISTER"
    assert report["rollback"]["error"] == "restore permission denied"
    backup = value.destination.parent / report["rollback"]["saved_backup"]
    assert (backup / "marker").read_text() == "previous"
