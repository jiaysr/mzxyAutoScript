# -*- coding: utf-8 -*-
"""公共战斗层日志降噪测试（不连设备）"""
from types import SimpleNamespace

from tasks.Battle import attack as attack_module
from tasks.Battle.attack import BattleAttack
from tasks.GameUi.navigation import battle as battle_module
from tasks.GameUi.navigation.battle import SimpleBattle


def test_target_name_logs_only_when_changed(monkeypatch):
    info = []
    debug = []
    monkeypatch.setattr(battle_module.logger, 'attr',
                        lambda name, text: info.append((name, text)))
    monkeypatch.setattr(battle_module.logger, 'debug',
                        lambda msg, *args: debug.append(msg % args if args else msg))

    class FakeOcr:
        text = '陵鱼'

        def detect_and_ocr(self, image, logDisplay=False):
            return [SimpleNamespace(ocr_text=self.text)]

    task = SimpleNamespace(
        device=SimpleNamespace(image=object()),
        exist_image=lambda: True,
        O_TARGET_NAME=FakeOcr(),
    )

    assert SimpleBattle.ui_target_name_direct(task) == '陵鱼'
    assert SimpleBattle.ui_target_name_direct(task) == '陵鱼'
    assert info == [('Target name', '陵鱼')]
    assert len(debug) == 1

    FakeOcr.text = '可爱雪人'
    assert SimpleBattle.ui_target_name_direct(task) == '可爱雪人'
    assert info == [('Target name', '陵鱼'), ('Target name', '可爱雪人')]


def test_relock_suppresses_click_log_and_keeps_whitelist_mismatch(monkeypatch):
    info = []
    debug = []
    monkeypatch.setattr(battle_module.logger, 'info',
                        lambda msg, *args: info.append(msg % args if args else msg))
    monkeypatch.setattr(battle_module.logger, 'debug',
                        lambda msg, *args: debug.append(msg % args if args else msg))

    class FakeDevice:
        def __init__(self):
            self.clicks = []

        def click(self, **kwargs):
            self.clicks.append(kwargs)

        def click_record_clear(self):
            pass

        def sleep(self, seconds):
            pass

    device = FakeDevice()
    task = SimpleNamespace(
        RELOCK_MAX_SWITCH=1,
        RELOCK_SETTLE=0.15,
        C_TARGET_BUTTON_CLICK=SimpleNamespace(coord=lambda: (1, 2)),
        device=device,
        screenshot=lambda: None,
        ui_target_attackable=lambda image=None: True,
        ui_target_name=lambda names=None: '路人甲',
        ocr_name_match=lambda text, expected: text == expected,
    )

    assert SimpleBattle.battle_relock_target(task, ['可爱雪人']) is False
    assert device.clicks[0]['control_name'] == 'BATTLE_TARGET'
    assert device.clicks[0]['log'] is False
    assert any('不在白名单' in message for message in info)
    assert any('快速补锁没锁到目标' in message for message in debug)


def test_battle_skill_loop_config_logs_only_once(monkeypatch):
    attrs = []
    infos = []
    rules = []
    monkeypatch.setattr(attack_module.logger, 'attr',
                        lambda name, text: attrs.append((name, text)))
    monkeypatch.setattr(attack_module.logger, 'info',
                        lambda msg, *args: infos.append(msg % args if args else msg))
    monkeypatch.setattr(attack_module.logger, 'hr',
                        lambda title, level=3: rules.append(title))

    task = SimpleNamespace(
        battle_release_config=lambda: {
            'clicks': 2, 'click_interval': 0.1, 'skill_interval': 0.1,
        },
        battle_use_normal_attack=lambda: False,
        screenshot=lambda: 'image',
    )

    for _ in range(2):
        assert BattleAttack.battle_skill_loop(
            task, [0], check_stop=lambda image: 'stop',
            include_attack=False, recheck_pending=False,
        ) == 'stop'

    assert [name for name, _ in attrs].count('释放节奏') == 1
    assert [name for name, _ in attrs].count('普通攻击') == 1
    assert rules.count('节奏式释放技能') == 1
    assert sum('技能顺序' in message for message in infos) == 1
    assert any('技能间隔' in text for name, text in attrs if name == '释放节奏')


def test_switch_target_once_clicks_without_waiting():
    class FakeDevice:
        def __init__(self):
            self.clicks = []
            self.cleared = 0

        def click(self, **kwargs):
            self.clicks.append(kwargs)

        def click_record_clear(self):
            self.cleared += 1

        def sleep(self, seconds):
            raise AssertionError('battle_switch_target_once 不应该等待')

    device = FakeDevice()
    task = SimpleNamespace(
        C_TARGET_BUTTON_CLICK=SimpleNamespace(coord=lambda: (11, 22)),
        device=device,
    )

    assert SimpleBattle.battle_switch_target_once(task) is True
    assert device.clicks == [{
        'x': 11, 'y': 22, 'control_name': 'BATTLE_TARGET', 'log': False,
    }]
    assert device.cleared == 1


def test_ui_target_name_rec_accepts_whitelisted_name(monkeypatch):
    attrs = []
    monkeypatch.setattr(battle_module.logger, 'attr',
                        lambda name, text: attrs.append((name, text)))

    class FakeRule:
        roi = (508, 4, 196, 39)

        def crop(self, image, roi):
            return image

        def pre_process(self, crop):
            return crop

        model = SimpleNamespace(ocr_single_line=lambda image: ('万事通', 0.99))

    task = SimpleNamespace(
        device=SimpleNamespace(image=SimpleNamespace(size=1)),
        exist_image=lambda: True,
        O_TARGET_NAME_COLOR=FakeRule(),
        TARGET_NAME_REC_MIN_SCORE=0.8,
        TARGET_NAME_REC_MAX_LEN=12,
    )

    assert SimpleBattle.ui_target_name_rec(task, ['万事通']) == '万事通'
    assert attrs == [('Target name', '万事通')]


def test_ui_target_name_rec_rejects_wrong_name_and_low_score():
    class FakeRule:
        roi = (508, 4, 196, 39)

        def crop(self, image, roi):
            return image

        def pre_process(self, crop):
            return crop

        def __init__(self, text, score):
            self.model = SimpleNamespace(ocr_single_line=lambda image: (text, score))

    def task(rule):
        return SimpleNamespace(
            device=SimpleNamespace(image=SimpleNamespace(size=1)),
            exist_image=lambda: True,
            O_TARGET_NAME_COLOR=rule,
            TARGET_NAME_REC_MIN_SCORE=0.8,
            TARGET_NAME_REC_MAX_LEN=12,
        )

    assert SimpleBattle.ui_target_name_rec(task(FakeRule('沙主', 0.99)), ['沙王']) == ''
    assert SimpleBattle.ui_target_name_rec(task(FakeRule('万事通', 0.5)), ['万事通']) == ''


def test_ui_target_name_uses_fast_path_when_names_given():
    calls = []

    task = SimpleNamespace(
        TARGET_NAME_DIRECT=True,
        TARGET_NAME_SCALES=(2, 3),
        TARGET_NAME_SCORE=0.5,
        O_TARGET_NAME=object(),
        ui_target_name_rec=lambda names: '幽灵',
        ui_target_name_direct=lambda: calls.append('direct') or '陵鱼',
    )

    assert SimpleBattle.ui_target_name(task, names=['幽灵']) == '幽灵'
    assert calls == []


def test_ui_target_name_falls_back_to_direct_only():
    calls = []
    task = SimpleNamespace(
        TARGET_NAME_DIRECT=True,
        ui_target_name_direct=lambda: calls.append('direct') or '',
    )

    assert SimpleBattle.ui_target_name(task) == ''
    assert calls == ['direct']
