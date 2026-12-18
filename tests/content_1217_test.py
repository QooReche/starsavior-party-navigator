"""PC 27438453. Exercise actual stage definitions, event order and trigger boundaries."""
import json
from pathlib import Path
import random
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from battlesim import api
from battlesim.mc import Battle, Ctx, Eff, support_report
from battlesim.rules import MC_OPTS
from battlesim.starsavior import cosmo_raid as C
from battlesim.starsavior.data import get_db
from battlesim.starsavior.foe import stage_waves, sudden_death, extra_boss_kill
from battlesim.starsavior.parser import Line

FAST = ['lacy', 'bell', 'ceres-sun-supporter', 'harley']
PARTY = ['wedding-carmen', 'bunny-charlotte', 'amora', 'tyria']
# 12/18(27495490)부터 보스 공용 패시브 12~16은 각 섹터 마지막 단계와 성간 610·620·630·640·650층에만 남음
STAGES = ['op/레이븐 월 시가지/SECTOR 46-36', 'op/모나스티르 산책로/SECTOR 47-36',
          'op/별부스러기 요새 지하/SECTOR 48-36', 'op/난파선의 해안가/SECTOR 49-36',
          'op/레이븐 월 산악지대/SECTOR 50-36']


def battle(key, level=0, **opts):
    if isinstance(key, int):
        key = STAGES[key - 12]
    waves = stage_waves(*key.split('/'))[1] if '/' in key else C.build_waves(key, 1, level)[0]
    defs, _ = api._norm_party({'units': PARTY}, get_db(), 'fixed', 'standard')
    b = Battle(defs, waves, random.Random(7), mc=dict(MC_OPTS, cosmo_raid_boss='on', **opts),
               leader=0, turn_limit=50, battle_mode='boss_kill')
    b.spawn_wave()
    return b, next(x for x in b.foes if x.d.boss)


def context(owner, actor, target, slot='기본기'):
    ctx = Ctx(owner, actor, actor.d.skills[slot])
    ctx.target, ctx.targets = target, [target]
    return ctx


def give(x, name, harmful=False):
    e = Eff(name, {}, 1, 2, x, harmful)
    e.stacks = 1
    x.eff[name] = e


class Content1217(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        C.use_data(ROOT/'data/cosmo_seasons/1025.json')

    @classmethod
    def tearDownClass(cls):
        C.use_data(None)

    def test_ranges(self):
        d = json.loads((ROOT/'data/foe_extension.json').read_text(encoding='utf8'))
        self.assertEqual(len(d['aux']['spawn']), 380)
        self.assertEqual(sum(len(s.get('se', [])) for s in d['s']), 34)
        self.assertEqual(len(d['g'][0]['tabs']), 5)
        self.assertEqual(len(d['g'][1]['tabs']), 4)
        for group in d['g']:
            for tab in group['tabs']:
                sector = tab.get('sec')
                n = 650 if tab['t'] == '성간 회랑' else 550
                expected = ([f'SECTOR {sector}-{i}' for i in range(1,37)] if sector
                            else [f'FLOOR {i}' for i in range(n-49, n+1)])
                self.assertEqual([s['n'] for s in tab['s']], expected)
                for st in tab['s']:
                    path = group['k'], tab['t'], st['n']
                    key = '|'.join(path)
                    actual, waves = stage_waves(*path)
                    self.assertEqual(actual['bp'], st['bp'])
                    self.assertEqual([[x.game_slot for x in w] for w in waves], d['aux']['slots'][key])
                    self.assertEqual(sudden_death()['stages'][key], d['aux']['sudden'][key])
                    self.assertEqual(key in extra_boss_kill(), key in d['boss_kill'])
                    self.assertFalse(support_report(sum(waves, [])))

    def test_standard(self):
        original = Battle.exec_line
        hits = set()
        def track(b, owner, ln, ctx):
            passive = ln.eff.get('boss_passive')
            if not passive or ln.eff.get('name') != effect:
                return original(b, owner, ln, ctx)
            target = b.allies[0] if n in (14, 15) else owner
            before = target.stack(effect)
            result = original(b, owner, ln, ctx)
            if target.stack(effect) > before:
                hits.add(passive)
            return result
        # 50-9 standard runs reach the post-attack stack but not a special hit.
        effects = ['공허 갑각(해제불가)', '공허 조류(해제불가)', '공허 부식(해제불가)',
                   '공허 잔향(해제불가)', '피해량 증가']
        with patch.object(Battle, 'exec_line', track):
            for n, key in enumerate(STAGES, 12):
                effect = effects[n - 12]
                hits.clear()
                r = api.simulate(FAST, {'stage':key}, dict(seed=7, n_runs=2, build='standard'))
                # 47-36·49-36·50-36 은 표준 육성 진행도가 0(12/18 하향 뒤에도). 이 셋은 패시브의 실제 중첩 증가(hits)로 검증
                if n not in (13, 15, 16):
                    self.assertGreater(r['outcome']['progress'], 0, key)
                self.assertFalse(r['unsupported']['runtime'])
                self.assertIn(f'NKM_UNIT_MON_BOSS_PASSIVE{n}', hits)
        for key in ['clo/성간 회랑/FLOOR 605','clo/성간 회랑/FLOOR 645']:
            r = api.simulate(PARTY, {'stage':key}, dict(seed=7, n_runs=1, build='standard'))
            self.assertGreater(r['outcome']['progress'], 0)
        for key in ('demoraigis_alpha','olbers','tyria'):
            for lv in (0,18):
                r = api.simulate(PARTY, {'cosmo_raid':dict(boss=key, level=lv)}, dict(seed=7,n_runs=2,build='standard'))
                self.assertGreater(r['outcome']['progress'], 0)
                self.assertFalse(r['unsupported']['runtime'])
                self.assertFalse(r['unsupported']['static'])
                self.assertEqual(len(r['cosmo_raid']['score_runs']),2)

    def test_amora_guard_crit(self):
        for key, count in [('olbers', 4), ('tyria', 2)]:
            with self.subTest(boss=key):
                b, boss = battle(key, 18)
                if key == 'tyria':
                    b.run_own(boss, context(boss, boss, b.allies[0]), 'own_post')
                a = next(x for x in b.allies if x.key == 'amora')
                # Amora ultimate: ATK 265%, area divisor 4, 30% per protected unit.
                base = b.atk_stat(a) * 2.65 * 1.85 / 4
                with patch.object(b, 'final_dmg', wraps=b.final_dmg) as damage:
                    b.cast(a, a.d.skills['궁극기'], target=boss)
                hits = [c.args for c in damage.call_args_list if c.args[0] is a]
                self.assertEqual(len(hits), count + 1)
                for hit in hits[:-1]:
                    self.assertIsNot(hit[1], boss)
                    self.assertAlmostEqual(hit[2], base * .7)
                hit = hits[-1]
                self.assertIs(hit[1], boss)
                self.assertAlmostEqual(hit[2], base * (1 + count * .3))
                self.assertTrue(hit[4])
                self.assertEqual(boss.taken, b.final_dmg(*hit))
                self.assertGreater(boss.taken, b.final_dmg(*hit[:4], False, *hit[5:]))

    def test_fixed(self):
        for stage, skill in [('op/네뷸라 스테이션/SECTOR 8-26', '공허 광선'),
                             ('op/모나스티르 시장/SECTOR 18-36', '데스 레이')]:
            b, _ = battle(stage)
            u = next(x for x in b.foes if '특수기' in x.d.skills and x.d.skills['특수기'].name == skill)
            ctx = context(u, u, b.allies[0], '특수기')
            b.run_own(u, ctx, 'own_post')
            name = '징벌 집행(해제불가)'
            self.assertTrue(u.eff[name].fixed)
            give(u, '공격력 증가')
            b.run_special(u, None, ctx, '자신에게 〈강화 해제〉 (강화효과 해제)')
            self.assertFalse(u.has('공격력 증가'))
            self.assertTrue(u.has(name))

    def test_12(self):
        b, u = battle(12)
        self.assertTrue(u.native_flag('force_crit'))
        self.assertAlmostEqual(u.mods()['red']['all'], .15)
        u.eff.pop('공허 갑각(해제불가)')
        for _ in range(5):
            b.run_own(u, context(u,u,b.allies[0]), 'own_post')
        self.assertEqual(u.stack('짓누르는 공허'), 0)
        self.assertTrue(u.has('공허 갑각(해제불가)'))
        self.assertEqual(u.stack('피해량 증가'), 5)
        with patch.object(b, '_defer_extra', return_value=True) as queue:
            for slot in ('특수기','궁극기'):
                b.run_own(u, context(u,u,b.allies[0],slot), 'own_post')
            self.assertEqual(queue.call_count,2)
        _, old = battle(12, boss_passive_1217=False)
        self.assertFalse(old.native_flag('force_crit'))

    def test_12_critical_roll(self):
        # Single hit and pre-rolled area hits. A normal 20% roll must fail.
        for slot, count in [('기본기', 1), ('궁극기', 2)]:
            for enabled, skill_force in [(True, False), (False, False), (False, True)]:
                with self.subTest(slot=slot, passive=enabled, skill_force=skill_force):
                    b, u = battle(12, boss_passive_1217=enabled)
                    ctx = context(u, u, b.allies[0], slot)
                    ctx.targets = b.allies[:count]
                    ctx.force_crit = skill_force
                    with patch.object(b.R(u.side), 'random', return_value=.99) as roll, \
                         patch.object(b, 'final_dmg', wraps=b.final_dmg) as damage:
                        b.deal(u, ctx)
                    hits = [(c.args[1], c.args[4]) for c in damage.call_args_list]
                    self.assertEqual(hits, [(v, enabled or skill_force) for v in ctx.targets])
                    self.assertTrue(all(v.taken > 0 for v in ctx.targets))
                    self.assertEqual(roll.call_count, 0 if enabled else count)

    def test_gauge_se(self):
        for n, change, expected in [(13, '감소', 3500), (15, '증가', 5000)]:
            with self.subTest(passive=n):
                b, boss = battle(n)
                x = boss if n == 13 else b.allies[0]
                x.gauge = 4000
                line = Line(f'[스킬 사용 후] 자신에게 행동 게이지 20%p {change}', '기본기', 'active')
                b.run_line(x, line, context(x, x, x))
                self.assertEqual(x.gauge, expected)

    def test_13(self):
        b,u = battle(13)
        self.assertEqual(b._gauge_delta(u,-1001),-250)
        u.gauge = 0
        for _ in range(7):
            b.fire(u,'enemy_ts',Ctx(u,b.allies[0],None))
        self.assertEqual(u.stack('스며드는 공허'),0)
        self.assertEqual(u.gauge,5000)
        self.assertTrue(u.has('공허 역습'))
        with patch.object(b,'_defer_extra',return_value=True) as queue:
            for _ in range(2):
                b.fire(u,'prehit_self',context(u,b.allies[0],u))
            self.assertEqual(queue.call_count,1)
        b.cast(u,u.d.skills['기본기'],target=b.allies[0])
        self.assertFalse(u.has('공허 역습'))

    def test_14(self):
        b,u = battle(14)
        self.assertAlmostEqual(b.allies[0].mods()['defp'],-.15)
        u.gauge = 0
        for _ in range(3):
            b.fire(u,'foe_pre_na',context(u,b.allies[0],u))
        self.assertEqual(u.gauge,3000)
        self.assertFalse(u.has('탐식하는 공허'))
        ctx = context(u,u,b.allies[0])
        ctx.targets = b.allies[:]
        give(b.allies[-1],'보호막')
        b.run_own(u,ctx,'own_pre')
        b.run_own(u,ctx,'own_post')
        self.assertEqual(u.stack('공허 포식(해제불가)'),1)
        b._expire_checks(skill=True)
        self.assertFalse(u.has('탐식하는 공허(보호막 확인)'))
        self.assertAlmostEqual(u.mods()['inc'],.20)

    def test_15(self):
        b,u = battle(15)
        x = b.allies[0]
        self.assertEqual(b._gauge_delta(x,1001),500)
        self.assertEqual(x.mods()['inc_slot']['특수기'],-.5)
        for _ in range(9):
            b.fire(u,'foe_post_any',context(u,x,u))
        self.assertFalse(u.has('공허의 반향'))
        self.assertEqual(u.mods()['tough'],1)
        self.assertAlmostEqual(u.mods()['spdp'],.30)

    def test_16(self):
        b,u = battle(16)
        x = b.allies[-1]
        u.last_damager = x
        ctx = context(u,x,u,'특수기')
        def damage(pen):
            return b.final_dmg(x, u, 10000, ctx, False, 0, pen, 1, None)
        full, reduced = damage(.5), damage(.3)
        self.assertGreater(reduced, 0)
        with patch.object(b,'roll_hit',return_value=True):
            b.fire(u,'hit_self',ctx)
            self.assertTrue(u.has('공격력 증가'))
            self.assertTrue(u.has('공허 장막(해제불가)'))
            self.assertAlmostEqual(u.mods()['pen_resist'],.2)
            shielded = damage(.5)
            self.assertLess(shielded, full)
            self.assertEqual(shielded, reduced)
            self.assertTrue(x.native_flag('silence_special'))
            self.assertEqual(x.eff['공허 봉인(해제불가)'].dur,3)
            x.cd.update({'궁극기':2, '특수기':0})
            self.assertEqual(b.choose_skill(x)[0].slot,'기본기')
            x.eff.pop('공허 봉인(해제불가)')
            give(x,'침묵 면역')
            b.fire(u,'hit_self',ctx)
            self.assertFalse(x.native_flag('silence_special'))

    def test_alpha_ex(self):
        b, u = battle('demoraigis_alpha', 18)
        x = b.allies[0]
        u.last_damager = x
        u.gauge = 0
        b.fire(u, 'prehit_self', context(u, x, u))
        self.assertEqual(u.gauge, 1000)
        give(u, '공격력 감소', True)
        give(u, '방어력 감소', True)
        b.fire(u, 'prehit_self', context(u, x, u))
        self.assertEqual(u.gauge, 1000)
        b.run_own(u, context(u, u, x), 'own_post')
        self.assertFalse(u.has('공격력 감소') or u.has('방어력 감소'))
        before = [a.hp for a in b.allies]
        b.fire(u, 'hit_self', context(u, x, u))
        self.assertEqual(b.rule_hits['chain_timing_queued'], 0)
        b.fire(u, 'hit_self', context(u, x, u))
        self.assertEqual(b.rule_hits['chain_timing_queued'], 4)
        b.flush_add_damage()
        self.assertTrue(all(a.hp < hp for a, hp in zip(b.allies, before)))

    def test_olbers_ex(self):
        b, u = battle('olbers', 18)
        x = b.allies[0]
        for _ in range(6):
            b.fire(u, 'hit_self', context(u, x, u))
        self.assertFalse(u.has('면역(해제불가)'))
        b.fire(u, 'hit_self', context(u, x, u))
        self.assertTrue(u.has('면역(해제불가)'))
        self.assertFalse(u.has('폭주 : 평정'))
        self.assertAlmostEqual(u.mods()['spdp'], .6)
        give(u, '영웅의 혼(해제불가)')
        for count, speed in enumerate((.5, .4, .3), 1):
            u.eff['영웅의 혼(해제불가)'].stacks = count
            b.fire(u, 'foe_post_any', context(u, x, u))
            self.assertAlmostEqual(u.mods()['spdp'], speed)

    def test_set36(self):
        b,u = battle('demoraigis_alpha',18)
        target = b.allies[0]
        seq = []
        original = b.exec_line
        def record(owner,ln,ctx):
            seq.append(ln.raw)
            original(owner,ln,ctx)
        for _ in range(3):
            b.run_own(u,context(u,u,target),'own_post')
        with patch.object(b,'exec_line',record):
            b.run_own(u,context(u,u,target,'특수기'),'own_post')
        self.assertEqual(u.stack('끝없는 장막'),4)
        self.assertFalse(any('버프 해제' in s for s in seq))
        b.run_own(u,context(u,u,target,'궁극기'),'own_post')
        self.assertEqual(u.stack('끝없는 장막'),5)

    def test_olbers(self):
        b,u = battle('olbers',18)
        x = b.allies[0]
        b.fire(u,'own_te',Ctx(u,u,None))
        chosen, = [v for v in b.foes if v.has('초즌')]
        self.assertIsNot(chosen,u)
        self.assertEqual(chosen.mods()['inc'],3)
        self.assertEqual(chosen.mods()['pen'],.5)
        for v in b.foes:
            if v is u:
                continue
            ctx = context(v,x,v)
            ctx.break_targets.add(v)
            b.fire(v,'hit_self',ctx)
            self.assertTrue(v.has('약화'))
        self.assertEqual(u.stack('영웅의 혼(해제불가)'),4)
        u.last_damager = x
        b.fire(u,'prehit_self',context(u,x,u))
        self.assertFalse(u.has('영웅의 혼(해제불가)'))
        self.assertAlmostEqual(u.mods()['red']['all'],-1)
        self.assertEqual(u.eff['혼의 균열(해제불가)'].clock,'any_turn')
        x.gauge = 0
        b.fire(u,'prehit_self',context(u,x,u))
        self.assertGreaterEqual(x.gauge,10000)
        self.assertEqual(chosen.mods()['atkp'], -10)
        expected = (b.atk_stat(chosen) + chosen.maxhp * 10) * 1.85 * .70
        with patch.object(b, 'final_dmg', wraps=b.final_dmg) as damage:
            b.run_own(u, context(u,u,x), 'own_post')
        self.assertTrue(chosen.dead)
        hit, = [call.args for call in damage.call_args_list if call.args[:2] == (chosen, chosen)]
        self.assertAlmostEqual(hit[2], expected)
        self.assertFalse(hit[4])
        b.run_own(u, context(u,u,x), 'own_post')
        self.assertEqual(b.rule_hits['summon'],1)
        self.assertEqual(b.foes[-1].slot,chosen.slot)
        self.assertEqual(b.foes[-1].element,chosen.element)
        self.assertTrue(u.has('폭주 : 격분'))

    def test_tyria(self):
        b,u = battle('tyria',18)
        x = b.allies[0]
        for i in range(3):
            b.run_own(u,context(u,u,x),'own_post')
            dolls = [v for v in b.foes if v.summoned and not v.dead]
            self.assertTrue(dolls)
            v = dolls[0]
            self.assertFalse(support_report([v.d]))
            v.gauge = 0
            b.fire(v,'enemy_ts',Ctx(v,x,None))
            self.assertEqual(v.gauge,2500)
            b.fire(v,'hit_self',context(v,x,v))
            self.assertEqual(v.gauge,0)
            b.kill(v,x)
            self.assertEqual(u.stack('어긋난 시계바늘(해제불가)'),i+1)
        b.fire(u,'enemy_ts',Ctx(u,x,None))
        self.assertTrue(u.has('트리거 버프'))
        b.fire(u,'hit_self',context(u,x,u))
        self.assertFalse(u.has('트리거 버프'))
        self.assertFalse(u.has('어긋난 시계바늘(해제불가)'))
        self.assertTrue(u.has('타임 패러독스'))
        self.assertEqual(u.mods()['red']['all'],-1)


if __name__ == '__main__':
    unittest.main()
