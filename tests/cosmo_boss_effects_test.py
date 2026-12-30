# -*- coding: utf-8 -*-
"""오르트로스·코스모 길레·괴리의 표상: 클라 직접 변환 효과가 실제 계산에 반영되는지 검사.

기능마다 (1) 값 검사, (2) 그 기능만 끈 변이에서 같은 검사가 실패하는지를 함께 본다.
클라 근거는 docs/cosmo_raid.md «시즌 1026 준비» 절. 자료 = tests/fixtures/cosmo_boss_effects.json(3단계 정의, 실제 시즌 아님).
"""
import random
import re
import sys
import unittest
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from battlesim import api
from battlesim import mc as M
from battlesim.mc import Battle, Ctx, line_kind, support_report
from battlesim.rules import MC_OPTS
from battlesim.starsavior import cosmo_raid as C
from battlesim.starsavior.data import get_db
from battlesim.starsavior.parser import Skill
from tools.build_foe_clash import SeConverter, Unconvertible

PARTY = ['wedding-carmen', 'bunny-charlotte', 'amora', 'tyria']
TASK, SCALE = '열 번째 과업(해제불가)', '용의 역린'
DAY, NIGHT, PRECEPT = '낮의 주기(해제불가)', '밤의 주기(해제불가)', '주기 계율'
ECHO, CRACK = '편애의 잔향(해제불가)', '심상 균열(해제불가)'
REST = ['잔재된 괴리(해제불가) %d단계' % n for n in (1, 2, 3)]


def attack(slot='시험', aoe=False, tg=None):
    sk = Skill(dict(sl=slot, n='시험 공격', ty='액티브', tg=tg or ('적 전체' if aoe else '적 단일'), act='공격',
                    cf=[100, 0, 0, 0], cd=0, nv=0, all=aoe))
    sk.ab = 0
    return sk


class BossEffects(unittest.TestCase):
    def setUp(self):
        C.use_data(ROOT / 'tests/fixtures/cosmo_boss_effects.json')

    def tearDown(self):
        C.use_data(None)

    def battle(self, key, level=0, **rules):
        waves, _ = C.build_waves(key, level=level)
        defs, _ = api._norm_party({'units': PARTY}, get_db(), 'fixed', 'standard')
        b = Battle(defs, waves, random.Random(7), mc=dict(MC_OPTS, cosmo_raid_boss='on', **rules),
                   leader=0, turn_limit=50, battle_mode='boss_kill')
        b.spawn_wave()
        self.assertFalse(support_report([b.gb.boss.d]))
        return b, b.gb.boss

    def hit(self, b, slot='시험', aoe=False, tg=None, actor=None):
        """아군 타격 1회. 구원자 고유 효과가 섞이지 않게 줄은 건너뜀."""
        actor = actor or b.allies[0]
        actor.d.stats['hit'] = 100000
        return b.cast(actor, attack(slot, aoe, tg), target=b.gb.boss, extra=True, skip_lines=True)

    def fails(self, check, *patches):
        """변이(기능 끄기)에서는 같은 검사가 실패해야 함."""
        for p in patches:
            p.start()
        try:
            with self.assertRaises(AssertionError):
                check()
        finally:
            for p in patches:
                p.stop()

    def without(self, pattern):
        original = Battle.line_ok
        return patch.object(Battle, 'line_ok', lambda b, u, l, c: False if re.search(pattern, l.raw) and u.side == 1
                            else original(b, u, l, c))

    # ---- 공통: 칸별 피해 감소
    def ratio(self, b, boss, slot, name, aoe=False):
        """효과가 있을 때/없을 때 증감 합의 차이(감소 상한에 걸리지 않게 _damage_mult 의 입력을 직접 봄)."""
        seen = []
        original = Battle._damage_mult

        def record(self_, inc, dec, critical=0.0):
            seen.append(dec)
            return original(self_, inc, dec, critical)
        with patch.object(Battle, '_damage_mult', record):
            for on in (True, False):
                saved = None if on else boss.eff.pop(name)
                b.dirty(boss)
                b.final_dmg(b.allies[0], boss, 1000.0, Ctx(b.allies[0], b.allies[0], attack(slot, aoe)), False, 0.0, 0.0, 1.0, None)
                if saved is not None:
                    boss.eff[name] = saved
                    b.dirty(boss)
        return seen[0] - seen[1]

    # ---- 오르트로스
    def check_rate_damage_up(self):
        """서사시의 종막: 맞는 대상 가운데 〈열 번째 과업〉 보유자에게만 +30%."""
        b, boss = self.battle('orthros')
        for x in (b.allies[1], b.allies[3]):
            b.put_eff(x, TASK, {}, dur=2, cat='debuff', src=boss, fixed=True)
        sk = boss.d.skills['궁극기']
        ctx = Ctx(boss, boss, sk)
        ctx.targets, ctx.target = list(b.allies), b.allies[0]
        b.run_own(boss, ctx, 'own_pre')
        self.assertEqual([round(ctx.local_by[x]['inc'], 6) for x in b.allies], [0, .3, 0, .3])
        self.assertEqual(ctx.inc, 0)
        self.assertGreater(b.rule_hits['client_se_rate_damage_up'], 0)
        # 실제 피해 함수까지 반영
        dmg = [b.final_dmg(boss, x, 1e6, ctx, False, 0.0, 1.0, 1.0, None) for x in b.allies]
        base = Ctx(boss, boss, sk)
        raw = [b.final_dmg(boss, x, 1e6, base, False, 0.0, 1.0, 1.0, None) for x in b.allies]
        self.assertEqual([d > r for d, r in zip(dmg, raw)], [False, True, False, True])

    def test_rate_damage_up(self):
        self.check_rate_damage_up()
        self.fails(self.check_rate_damage_up, patch.object(Battle, 'run_per_target', lambda *a: None))
        b, boss = self.battle('orthros', client_se_27103103=False)
        ctx = Ctx(boss, boss, boss.d.skills['궁극기'])
        ctx.targets, ctx.target = list(b.allies), b.allies[0]
        for x in b.allies:
            b.put_eff(x, TASK, {}, dur=2, cat='debuff', src=boss, fixed=True)
        b.run_own(boss, ctx, 'own_pre')
        self.assertEqual(sum(ctx.local_by[x]['inc'] for x in b.allies), 0)

    def check_debuff_extend(self):
        """용살자의 서사: 〈열 번째 과업〉 보유자가 단일 공격하면 그 공격자의 약화만 +1턴."""
        def run(task=True, aoe=False, tg=None):
            b, boss = self.battle('orthros')
            a, other = b.allies[0], b.allies[1]
            for x in (a, other):
                b.put_eff(x, '시험 약화', {}, dur=2, cat='debuff', src=boss, fixed=False)
                b.put_eff(x, '시험 강화', {}, dur=2, cat='buff', src=x, fixed=False)
                if task:
                    b.put_eff(x, TASK, {}, dur=1, cat='debuff', src=boss, fixed=True)
            self.hit(b, aoe=aoe, tg=tg)
            return [x.eff['시험 약화'].dur for x in (a, other)] + [a.eff['시험 강화'].dur] + ([a.eff[TASK].dur] if task else [])
        self.assertEqual(run(), [3, 2, 2, 2])                     # 해제불가 약화도 연장, 강화·다른 아군은 그대로
        self.assertEqual(run(tg='반응 대상(적)'), [3, 2, 2, 2])     # 클라 단일 유형은 반응 대상 포함
        self.assertEqual(run(aoe=True), [2, 2, 2, 1])
        self.assertEqual(run(task=False), [2, 2, 2])

    def test_debuff_extend(self):
        self.check_debuff_extend()
        self.fails(self.check_debuff_extend, self.without('효과 지속 턴'))

    def check_scale(self):
        b, boss = self.battle('orthros')
        actor = b.allies[0]
        sk = Skill(dict(sl='특수기', n='시험 비공격', ty='액티브', tg='자신', act='비공격', cf=[0, 0, 0, 0], cd=0, nv=0))
        b.cast(actor, sk, target=actor, extra=True, skip_lines=True)
        self.assertTrue(boss.has(SCALE))
        self.assertEqual(boss.eff[SCALE].dur, 2)
        self.assertAlmostEqual(self.ratio(b, boss, '궁극기', SCALE), -.5)
        self.assertAlmostEqual(self.ratio(b, boss, '궁극기', SCALE, aoe=True), -1.0)
        self.assertAlmostEqual(self.ratio(b, boss, '특수기', SCALE), 0)

    def test_scale(self):
        self.check_scale()
        original = M._add_prop
        self.fails(self.check_scale, patch.object(
            M, '_add_prop', lambda m, k, v, s: None if k == '궁극기 피해 감소' else original(m, k, v, s)))

    def check_blood(self):
        """뜨거운 용의 피: 단일 피격 4회마다 기본기 추가 발동 후 중첩 해제, 전체 공격은 세지 않음."""
        b, boss = self.battle('orthros')
        self.hit(b, aoe=True)
        self.assertEqual(boss.stack('뜨거운 용의 피'), 0)
        for n in (1, 2, 3):
            self.hit(b)
            self.assertEqual(boss.stack('뜨거운 용의 피'), n)
        self.assertEqual(boss.cast_count['기본기(추가)'], 0)
        self.hit(b)
        self.assertEqual(boss.stack('뜨거운 용의 피'), 0)
        self.assertEqual(boss.cast_count['기본기(추가)'], 1)

    def test_blood(self):
        self.check_blood()
        self.fails(self.check_blood, self.without('〈뜨거운 용의 피〉'))

    # ---- 코스모 길레
    def check_precept(self):
        """엄중한 계율: 스킬 뒤 자신의 약화 개수만큼(최대 4) 〈주기 계율〉, 하나마다 기본기 피해 감소 -30%, 턴 시작에 전부 해제."""
        for count, want in ((0, 0), (1, 1), (3, 3), (6, 4)):
            b, boss = self.battle('gille_enforcer')
            for i in range(count):
                b.put_eff(boss, '시험 약화%d' % i, {}, dur=3, cat='debuff', src=b.allies[0], fixed=False)
            b.cast(boss, boss.d.skills['기본기'], target=b.allies[0])
            self.assertEqual(boss.stack(PRECEPT), want)
            if want:
                self.assertAlmostEqual(self.ratio(b, boss, '기본기', PRECEPT), -.3 * want)
                self.assertAlmostEqual(self.ratio(b, boss, '궁극기', PRECEPT), 0)
                b.fire(boss, 'own_ts', Ctx(boss, boss, None))
                self.assertFalse(boss.has(PRECEPT))

    def test_precept(self):
        kinds = {line_kind(l) for l in self.battle('gille_enforcer')[1].d.lines if l.raw.endswith("'주기 계율' 해제")}
        self.assertEqual(kinds, {'own_ts'})
        self.check_precept()
        original = M._add_prop
        self.fails(self.check_precept, patch.object(
            M, '_add_prop', lambda m, k, v, s: None if k == '기본기 피해 감소' else original(m, k, v, s)))
        self.fails(self.check_precept, self.without('효과 개수 이상: 3'))

    def check_resist(self):
        """낮의 주기: 피격한 그 시전 동안만 효과 저항·절대 저항 -500% → 저항이 아무리 높아도 적중."""
        b, boss = self.battle('gille_enforcer')
        actor = b.allies[0]
        actor.element = None
        boss.d.stats.update(er=100000, der=100000)      # 1000%: 해당 효과가 없으면 적중 불가
        got = []
        original = Battle._expire_checks

        def before_expire(self_, *a, **kw):
            if kw.get('skill') and not got:
                m = boss.mods()
                got.append((round(m['er'], 6), round(m['der'], 6)))
            return original(self_, *a, **kw)
        with patch.object(Battle, '_expire_checks', before_expire):
            self.assertTrue(boss.has(DAY))
            self.hit(b)
        self.assertEqual(got, [(-5.0, -5.0)])
        self.assertEqual((boss.mods()['er'], boss.mods()['der']), (0, 0))
        # 적중식: 절대 저항 -500% 가 확정 적중을 만듦
        boss.d.stats.update(er=100000, der=0)
        ctx = Ctx(actor, actor, attack())
        self.assertFalse(any(b.roll_hit(actor, ctx, boss, None) for _ in range(100)))
        b.fire(boss, 'prehit_self', self.incoming(b, boss, actor))
        self.assertTrue(all(b.roll_hit(actor, ctx, boss, None) for _ in range(100)))

    def incoming(self, b, boss, actor, slot='시험'):
        ctx = Ctx(boss, actor, attack(slot))
        ctx.targets, ctx.target, ctx.hit_victim = [boss], boss, boss
        ctx.local = defaultdict(lambda: defaultdict(float))
        return ctx

    def test_resist(self):
        self.check_resist()
        original = M._add_prop
        for key in ('절대 저항', '효과 저항'):
            self.fails(self.check_resist, patch.object(
                M, '_add_prop', lambda m, k, v, s, key=key: None if k == key else original(m, k, v, s)))
        # 밤에는 걸리지 않음
        b, boss = self.battle('gille_enforcer')
        b.cast(boss, boss.d.skills['기본기'], target=b.allies[0])
        self.assertTrue(boss.has(NIGHT) and not boss.has(DAY))
        b.fire(boss, 'prehit_self', self.incoming(b, boss, b.allies[0]))
        self.assertEqual(boss.mods()['der'], 0)
        b.cast(boss, boss.d.skills['기본기'], target=b.allies[0])
        self.assertTrue(boss.has(DAY) and not boss.has(NIGHT))

    def check_night_ult(self):
        b, boss = self.battle('gille_enforcer')
        b.cast(boss, boss.d.skills['기본기'], target=b.allies[0])
        boss.cd['궁극기'], boss.gauge = 3, 1000.0
        self.hit(b, slot='특수기')
        self.assertEqual((boss.cd['궁극기'], boss.gauge), (3, 1000.0))
        self.hit(b, slot='궁극기')
        self.assertEqual((boss.cd['궁극기'], boss.gauge), (2, 4000.0))

    def test_night_ult(self):
        self.check_night_ult()
        self.fails(self.check_night_ult, self.without('궁극기 쿨타임 1턴 감소'))

    # ---- 괴리의 표상
    def turn(self, b, boss, slot='기본기'):
        """행동 1회 + 반응 예약·실행(본 행동 경로의 순서)."""
        b._react_q, b._react_seen, b._hit_log = [], set(), []
        for x in b.allies:
            x.hp = x.maxhp
        ctx = b.cast(boss, boss.d.skills[slot], target=b.allies[0])
        b._check_foe_react(boss, ctx, timing_filter=None)
        b._run_reactions()
        b._react_q = None

    def steps(self, boss):
        return [boss.has(n) for n in REST]

    def check_erase(self):
        """단죄 3회에 1→2→3단계, 그다음 공격에서 〈소거〉가 행동 게이지 최고 적에게 발동하고 단계가 풀림."""
        b, boss = self.battle('disparity')
        self.turn(b, boss, '궁극기')
        self.assertEqual(boss.stack(ECHO), 7)
        for n in range(3):
            self.turn(b, boss)
            self.assertEqual(self.steps(boss), [i == n for i in range(3)])
            self.assertEqual(boss.cast_count['특수기(추가)'], 0)
        victim = b.allies[2]
        for i, x in enumerate(b.allies):
            x.gauge = 9000.0 if x is victim else 1000.0 * i
            x.cd.update({s: 0 for s in x.cd})
        with patch.object(b, 'roll_hit', return_value=True):
            self.turn(b, boss)
        self.assertEqual(boss.cast_count['특수기(추가)'], 1)
        self.assertEqual(self.steps(boss), [False] * 3)
        self.assertEqual([x.has('조율 왜곡(해제불가)') for x in b.allies], [x is victim for x in b.allies])
        self.assertEqual(victim.gauge, 0)
        for x in b.allies:
            for slot, sk in x.d.skills.items():
                if sk.cd:
                    self.assertEqual(x.cd[slot], 1 if x is victim else 0)

    def check_cadence(self):
        """단계 이름과 무관하게 〈소거〉 발동 시점만 봄: 단죄 4·8회째."""
        b, boss = self.battle('disparity')
        self.turn(b, boss, '궁극기')
        got = []
        for _ in range(8):
            self.turn(b, boss)
            got.append(boss.cast_count['특수기(추가)'])
        self.assertEqual(got, [0, 0, 0, 1, 1, 1, 1, 2])

    def test_erase(self):
        self.check_erase()
        self.check_cadence()
        self.fails(self.check_erase, patch.object(Battle, '_check_foe_react', lambda *a, **k: None))
        self.fails(self.check_erase, self.without('스킬 쿨타임 1턴 증가'))
        # 단계 이름이 합쳐지면(표시 이름 그대로) 진행이 깨짐
        load = C.load

        def merged(*args):
            import json
            return json.loads(re.sub(r'(잔재된 괴리\(해제불가\)) \d단계', r'\1', json.dumps(load(*args), ensure_ascii=False)))
        b = merged()
        self.assertNotIn(REST[0], str(b))
        self.fails(self.check_cadence, patch.object(C, 'load', merged))

    def check_crack(self):
        """편애의 잔향 7중첩을 특수기·궁극기 피격으로 모두 깎으면 심상 균열(특수기·궁극기 피해 감소 -120%) + 적 전체 모든 쿨 -1."""
        b, boss = self.battle('disparity')
        boss.maxhp = boss.hp = 1e12
        self.turn(b, boss, '궁극기')
        self.turn(b, boss)
        self.assertTrue(boss.has(REST[0]))
        for x in b.allies:
            x.cd.update({s: 5 for s in x.cd})
        self.hit(b, slot='기본기')
        self.assertEqual(boss.stack(ECHO), 7)
        for n in range(6):
            self.hit(b, slot='특수기' if n % 2 else '궁극기')
        self.assertEqual((boss.stack(ECHO), boss.has(CRACK)), (1, False))
        self.assertTrue(all(v == 5 for x in b.allies for v in x.cd.values()))
        self.hit(b, slot='궁극기')
        self.assertEqual((boss.stack(ECHO), boss.has(CRACK)), (0, True))
        self.assertTrue(all(v == 4 for x in b.allies for v in x.cd.values()))
        self.assertEqual(self.steps(boss), [False] * 3)
        for slot, want in (('특수기', -1.2), ('궁극기', -1.2), ('기본기', 0)):
            self.assertAlmostEqual(self.ratio(b, boss, slot, CRACK), want)
        self.assertAlmostEqual(self.ratio(b, boss, '기본기', '기본기 받는 피해 감소'), .5)
        self.hit(b, slot='궁극기')      # 체크용 버프가 풀려 다시 발동하지 않음
        self.assertTrue(all(v == 4 for x in b.allies for v in x.cd.values()))

    def test_crack(self):
        self.check_crack()
        self.fails(self.check_crack, self.without('스킬 쿨타임 1턴 감소'))
        original = M._add_prop
        for key in ('특수기 피해 감소', '기본기 피해 감소'):
            self.fails(self.check_crack, patch.object(
                M, '_add_prop', lambda m, k, v, s, key=key: None if k == key else original(m, k, v, s)))

    # ---- 챌린지 효과 15·16·17(직접 변환)
    def check_challenges(self):
        b, boss = self.battle('orthros', 18)
        ln = next(l for l in boss.d.lines if '노바 포스 -2' in l.raw)
        b.team_nova = 5
        ctx = Ctx(boss, boss, boss.d.skills['기본기'])
        ctx.targets, ctx.target = [b.allies[0]], b.allies[0]
        b.run_line(boss, ln, ctx)
        self.assertEqual(b.team_nova, 3)
        b, boss = self.battle('gille_enforcer', len(C.boss_data('gille_enforcer')['levels']))
        for n in range(5):
            ctx = self.incoming(b, boss, b.allies[0])
            boss.gauge = 0.0
            b.fire(boss, 'prehit_self', ctx)
            self.assertAlmostEqual(ctx.local[boss]['red'], .3 if n <= 3 else 0)
            self.assertEqual(boss.gauge, 1000.0 if n == 0 else 0)
            b.put_eff(boss, '시험 약화%d' % n, {}, dur=3, cat='debuff', src=b.allies[0], fixed=False)

    def test_challenges(self):
        self.check_challenges()
        for text in ('노바 포스', '자신 약화효과 개수 이하', '자신에게 약화효과 없음'):
            self.fails(self.check_challenges, self.without(text))

    def test_simulation(self):
        for b in C.load()['bosses']:
            self.assertTrue(b['sim'], b.get('unsupported'))
            for level in (0, len(b['levels'])):
                r = api.simulate(PARTY, {'cosmo_raid': dict(boss=b['key'], level=level)}, dict(n_runs=2, seed=7, build='standard'))
                self.assertGreater(r['outcome']['progress'], 0)
                self.assertFalse(r['unsupported']['static'])
                self.assertFalse(r['unsupported']['runtime'])


class FakeTables:
    """변환기 문법만 보는 가공 표(클라 원문 아님)."""
    auto_target, summon, dt, damage_scale = {7: {'IsLastDamageTarget': True}}, {}, {}, 1.85

    def __init__(self, buff, se=None, cond=None):
        self.buff = {'B': dict(m_BuffStrID='B', m_BuffName='시험 효과', **buff), 'X': dict(m_BuffStrID='X', m_BuffName='표지')}
        self.cond = {1: dict(Id=1, **cond)} if cond else {}
        self.se = {'S': dict(m_BuffStrID='B', m_BuffTargetType='NSETT_TARGET', m_BuffLifeTurn=0,
                             m_Condition={'m_ActiveType': 'NSEAT_SKILL_END'}, **({'SkillConditionId': 1} if cond else {}))}
        self.se['S'].update(se or {})
        self.strings = {}

    def ko(self, key):
        return key

    def buff_name(self, bid):
        return self.buff[bid]['m_BuffName']


class ConverterTest(unittest.TestCase):
    def line(self, buff, se=None, cond=None, native=True):
        conv = SeConverter(FakeTables(buff, se, cond))
        conv.native = native
        return conv.convert('S')['line']

    def test_native_only(self):
        cases = [
            (dict(SkillCoolturnUp=True), dict(SkillCoolturnUpValue=1), None, '스킬 대상에게 스킬 쿨타임 1턴 증가'),
            (dict(SkillCoolturnDown=True), dict(SkillCoolturnDownValue=2), None, '스킬 대상에게 스킬 쿨타임 2턴 감소'),
            (dict(DebuffTurnIncrease=True), dict(BuffTurnChangeValue=1, m_BuffTargetType='NSETT_AUTO_ENEMY', AutoTargetId=7), None,
             '적 1명(자동 지정)에게 효과 지속 턴 +1'),
        ]
        for stat, label in (('SKILL_ATTACK', '기본기'), ('SKILL_SPECIAL', '특수기'), ('SKILL_HYPER', '궁극기')):
            cases.append((dict(TurnInfinite=True, Stats=[dict(NKM_STAT_TYPE='NST_RATE_DAMAGE_REDUCE_' + stat, NKM_STAT_TYPE_RATE=-3000)]),
                          None, None, '%s 피해 감소 -30%%' % label))
        cases.append((dict(Stats=[dict(NKM_STAT_TYPE='NST_RATE_DEFINITE_EFFECT_EVADE', NKM_STAT_TYPE_RATE=-50000)]), None, None, '절대 저항 -500%'))
        cases.append((dict(TurnInfinite=True), dict(m_Condition={'m_ActiveType': 'NSEAT_DAMAGE_START'}),
                      {'MyEffectiveDamageStart': {'IsSingleEnemyTargetType': True}}, '단일 적 대상 유형: 예'))
        cases.append((dict(TurnInfinite=True), dict(m_Condition={'m_ActiveType': 'NSEAT_SKILL_START'}),
                      {'OnMyAttack': {'TargetBuffStrId': ['X'], 'RateDamageUp': True}}, '대상이 보유: 표지; 피해 증가(조건부): 예'))
        for buff, se, cond, want in cases:
            with self.subTest(want=want):
                self.assertIn(want, self.line(buff, se, cond))
                # 데이터북 경유 조각(native 아님)의 변환 범위는 그대로: 거절되거나 새 문구가 나오지 않음
                try:
                    old = self.line(buff, se, cond, native=False)
                except (Unconvertible, KeyError):
                    old = ''
                self.assertNotIn(want, old)

    def test_unknown_stays_unsupported(self):
        for buff, se, cond in [
                (dict(BuffTurnIncrease=True), dict(BuffTurnChangeValue=1), None),
                (dict(DebuffTurnDecrease=True), dict(BuffTurnChangeValue=1), None),
                (dict(DebuffTurnIncrease=True), None, None),
                (dict(SkillCoolturnDown=True), dict(SkillCoolturnDownValue=0), None),
                (dict(TurnInfinite=True), None, {'AfterMyAttack': {'RateDamageUp': True}}),
                (dict(TurnInfinite=True), None, {'AfterMyAttack': {'IsSingleEnemyTargetType': True}}),
                (dict(TurnInfinite=True, Stats=[dict(NKM_STAT_TYPE='NST_UNKNOWN', NKM_STAT_TYPE_RATE=1)]), None, None)]:
            with self.subTest(buff=buff, cond=cond), self.assertRaises(Unconvertible):
                self.line(buff, se, cond)


if __name__ == '__main__':
    unittest.main()
