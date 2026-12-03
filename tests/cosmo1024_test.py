"""Single-step season contract and guarded client adapter; no private account input."""
import copy
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from battlesim import api
from battlesim.starsavior import cosmo_raid as C
from battlesim.starsavior.boss_registry import expand, cosmo_registration
from battlesim.mc import Battle, Ctx, line_kind, support_report
from battlesim.starsavior.parser import Skill
from battlesim.rules import MC_OPTS
from battlesim.starsavior.data import get_db
from tools.tables import common_strings_path

PARTY = ['wedding-carmen', 'bunny-charlotte', 'amora', 'tyria']


class Cosmo1024Test(unittest.TestCase):
    def setUp(self):
        C.use_data(ROOT/'data/cosmo_seasons/1024.json')
        self.g = C.load()

    def tearDown(self):
        C.use_data(None)

    def test_single_step(self):
        self.assertEqual(self.g['season']['id'], 1024)
        self.assertEqual(self.g['season']['src'], ['notice'])
        self.assertIn('예정', self.g['season']['startNote'])
        for b in self.g['bosses']:
            self.assertEqual([s['step'] for s in b['steps']], [1])
            self.assertEqual(C.step_row(b)['stage'], 3)
            self.assertTrue(b['requiresStarChallengeUnlock'])
            self.assertTrue(C.step_row(b)['difficultyGroup'])
            for bad in (0, 2, 3, True, '1'):
                with self.assertRaises(ValueError):
                    C.build_waves(b, bad)
            with self.assertRaises(ValueError):
                C.cosmo_score(self.g, 0, .5, 0, 4, False, b, 3)

    def check_scale(self):
        for key in ('demoraigis_alpha', 'carnelia'):
            w0, _ = C.build_waves(key, level=0)
            w6, meta = C.build_waves(key, 1, 6)
            assert meta['cosmo_raid']['step'] == 1
            assert w6[0][0].stats['hp'] > w0[0][0].stats['hp']
            assert w6[0][0].stats['atk'] > w0[0][0].stats['atk']
            assert C.boss_data(key)['steps'][0]['clientEvidence'][0]['unit'] == C.boss_data(key)['steps'][0]['unit']

    def test_scale_simulation_and_mutant(self):
        self.check_scale()
        with patch.object(C, '_scale_stats', lambda stats, row: dict(stats)):
            with self.assertRaises(AssertionError):
                self.check_scale()
        for key in ('demoraigis_alpha', 'carnelia'):
            r = api.simulate(PARTY, {'cosmo_raid': {'boss': key, 'level': 6}},
                             {'n_runs': 2, 'seed': 7, 'build': 'standard'})
            self.assertGreater(r['outcome']['progress'], 0)
            self.assertEqual(r['encounter']['cosmo_raid']['step'], 1)
            self.assertGreater(len(r['cosmo_raid']['score_runs']), 0)

    def test_score_parity_and_mutant(self):
        cases = []
        for b in self.g['bosses']:
            for f in (0, .4999, .5, .9999, 1):
                for lv in (0, 1, 6, 18):
                    cases.append([lv, f, 0, 4, f == 1, b['key'], 1])
        def scores():
            return [C.cosmo_score(self.g, *args) for args in cases]
        expected = scores()
        code = "const fs=require('fs'),C=require('./cosmo_raid');const [g,c]=JSON.parse(fs.readFileSync(0,'utf8')); console.log(JSON.stringify(c.map(a=>C.cosmoScore(g,...a))));"
        p = subprocess.run(['node', '-e', code], input=json.dumps([self.g, cases]),
                           cwd=ROOT, text=True, encoding='utf-8', capture_output=True, check=True)
        self.assertEqual(expected, json.loads(p.stdout))
        with patch.object(C, 'level_row', lambda b, level: None):
            self.assertNotEqual(scores(), expected)
        # Exact .5 round-up, independent of real-season divisibility.
        g = copy.deepcopy(self.g)
        b = g['bosses'][0]
        b['steps'][0].update(base=1, maxDamage=0, survivor=0, remainTurn=0)
        b['levels'][0].update(scoreBonus=5000, half=0, kill=0)
        self.assertEqual(C.cosmo_score(g, 1, 0, 0, 0, False), 2)
        p = subprocess.run(['node','-e',code], input=json.dumps([g, [[1,0,0,0,False,b['key'],1]]]),
                           cwd=ROOT, text=True, encoding='utf-8', capture_output=True, check=True)
        self.assertEqual(json.loads(p.stdout), [2])

    def test_client_layout_and_guard(self):
        b = C.boss_data('night_despair')
        self.assertEqual(cosmo_registration(b['key'])['adapter'], 'client')
        self.assertTrue(b['sim'])
        self.assertFalse(b.get('unsupported'))
        st = C.step_row(b)
        cfg = dict(model='client', mechanics=[], isBoss=True, row=None, effects={}, season_buffs=[])
        waves = C.client_model_waves(b, cfg, st, None, str(ROOT))
        self.assertEqual([d.slot for d in waves[0]], [0, 2, 4])
        self.assertEqual([d.boss for d in waves[0]], [False, True, False])
        self.assertEqual([d.cosmo['isBoss'] for d in waves[0]], [False, True, False])
        defs, _ = api._norm_party({'units': PARTY}, get_db(), 'fixed', 'standard')
        battle = Battle(defs, waves, random.Random(7), mc=dict(MC_OPTS, cosmo_raid_boss='on'),
                        leader=0, turn_limit=50, battle_mode='boss_kill')
        battle.spawn_wave()
        self.assertEqual(battle.gb.boss.d.slot, 2)

    def night(self, spawn=True, party=None, key='night_despair', level=0, **rules):
        waves, _ = C.build_waves(key, level=level)
        defs, _ = api._norm_party({'units': party or PARTY}, get_db(), 'fixed', 'standard')
        b = Battle(defs, waves, random.Random(7), mc=dict(MC_OPTS, cosmo_raid_boss='on', **rules),
                   leader=0, turn_limit=50, battle_mode='boss_kill')
        if spawn:
            b.spawn_wave()
        return b

    def check_start(self):
        b = self.night()
        left, boss, right = b.foes
        self.assertEqual(boss.spd(), 0)
        self.assertEqual(boss.cd['궁극기'], 0)
        self.assertEqual(boss.mods()['guard'], .5)
        self.assertTrue(boss.native_flag('debuff_ban'))
        for shadow in (left, right):
            self.assertTrue(shadow.native_flag('immortal'))
            b.apply_damage(b.allies[0], shadow, shadow.maxhp * 2, 'hit')
            self.assertEqual(shadow.hp, 1)
            self.assertFalse(shadow.dead)
        self.assertFalse(support_report([x.d for x in b.foes]))

    def test_start_and_mutation(self):
        self.check_start()
        original = Battle.line_ok
        with patch.object(Battle, 'line_ok', lambda b,u,l,c: False if getattr(u.d,'native_se',False)
                          and line_kind(l) == 'wave_start' else original(b,u,l,c)):
            with self.assertRaises(AssertionError):
                self.check_start()
        b = self.night(client_se_27103103=False)
        self.assertGreater(b.gb.boss.spd(), 0)

    def attack(self, b, *, aoe=False, target=None):
        actor = b.allies[0]
        actor.element = None
        actor.d.stats['hit'] = 100000
        sk = Skill(dict(sl='시험', n='시험 공격', ty='액티브', tg='적 전체' if aoe else '적 단일',
                        act='공격', cf=[100,0,0,0], cd=0, nv=0, all=aoe))
        sk.ab = 1
        ctx = b.cast(actor, sk, target=target or b.foes[0])
        b.flush_add_damage()
        return ctx

    def check_break(self, aoe=False):
        b = self.night()
        left, boss, right = b.foes
        for x in b.foes:
            x.sa = 1
        records = []
        original = b._apply_chain_amount
        def record(owner, victim, amount, true):
            records.append((owner, victim, amount, true))
            return original(owner, victim, amount, true)
        with patch.object(b, '_apply_chain_amount', record):
            self.attack(b, aoe=aoe)
            self.assertEqual(len(records), 3 if aoe else 1)
            for owner, victim, amount, true in records:
                self.assertIs(victim, boss)
                self.assertEqual(amount, int(boss.maxhp * .03))
                self.assertTrue(true)
            count = len(records)
            # Subsequent hits during break are not a new -1 break event.
            self.attack(b, aoe=aoe)
            self.assertEqual(len(records), count)
        self.assertEqual(boss.stack('일그러진 위상(해제불가)'), 3 if aoe else 1)
        self.assertAlmostEqual(boss.mods()['red']['aoe'], -.3 if aoe else -.1)
        for x in b.allies:
            self.assertEqual(x.shield_total(), int(x.maxhp * .25) * (3 if aoe else 1))
        self.assertEqual(left.stack('종언의 발걸음(해제불가)'), 3 if aoe else 1)
        self.assertEqual(right.stack('종언의 발걸음(해제불가)'), 3 if aoe else 1)
        self.assertTrue(all(not x.has('격파 대상 확인용 버프') for x in b.foes))
        self.assertGreater(b.rule_hits['client_se_damage_start'], 0)

    def test_break_counts_and_mutations(self):
        self.check_break()
        self.check_break(aoe=True)
        # Multiple attack events in one cast keep one break event per victim.
        original_tough = Battle.tough_hit
        def multi(b, a, v, ctx):
            for _ in range(3):
                original_tough(b, a, v, ctx)
        with patch.object(Battle, 'tough_hit', multi):
            self.check_break(aoe=True)
        original = Battle.line_ok
        # Each independently required family must make the assertions fail.
        for family in ('prehit_ally', 'hit_ally', 'chain', 'shield', 'aoe_red'):
            def enabled(b, u, ln, ctx):
                if getattr(u.d, 'native_se', False):
                    if (line_kind(ln) == family or ln.eff['kind'] == family or
                        (family == 'shield' and '보호막 =' in ln.raw) or
                        (family == 'aoe_red' and ln.eff.get('name') == '일그러진 위상(해제불가)')):
                        return False
                return original(b, u, ln, ctx)
            with self.subTest(family=family), patch.object(Battle, 'line_ok', enabled):
                with self.assertRaises(AssertionError):
                    self.check_break()
        original_cond = Battle.cond_ok
        def broken_state(b,u,ln,ctx):
            previous = ctx.break_targets
            ctx.break_targets = {x for x in b.foes if x.broken}
            try:
                return original_cond(b,u,ln,ctx)
            finally:
                ctx.break_targets = previous
        with patch.object(Battle,'cond_ok',broken_state):
            with self.assertRaises(AssertionError):
                self.check_break()

    def check_zero_lifetime(self):
        b=self.night()
        boss,actor=b.gb.boss,b.allies[0]
        ln=next(ln for ln in boss.d.lines if line_kind(ln)=='prehit_ally')
        ctx=Ctx(boss,actor,actor.d.skills['기본기'])
        ctx.targets,ctx.target=[b.foes[0]],b.foes[0]
        b.run_line(boss,ln,ctx)
        self.assertTrue(all(x.has('격파 대상 확인용 버프') for x in b.foes))
        b._expire_checks(skill=True)
        self.assertTrue(all(not x.has('격파 대상 확인용 버프') for x in b.foes))

    def test_zero_lifetime_and_mutation(self):
        self.check_zero_lifetime()
        with patch.object(Battle,'_expire_checks',lambda *a,**kw:None):
            with self.assertRaises(AssertionError):
                self.check_zero_lifetime()

    def check_local(self):
        b = self.night()
        left, boss, _ = b.foes
        sk = left.d.skills['기본기']
        ctx = Ctx(left, left, sk)
        ctx.targets, ctx.target = [b.allies[0]], b.allies[0]
        b.run_own(left, ctx, 'own_pre')
        self.assertEqual(ctx.pen, 1)
        self.assertEqual(Ctx(left,left,sk).pen, 0)
        before = boss.gauge
        b.fire_side(left, ctx, 'ally_post')
        self.assertEqual(boss.gauge - before, 1000)
        before = boss.gauge
        b.fire_side(boss, Ctx(boss,boss,boss.d.skills['기본기']), 'ally_post')
        self.assertEqual(boss.gauge, before)

    def test_local_penetration_and_action_gauge(self):
        self.check_local()
        original = Battle.line_ok
        for kind in ('own_pre', 'ally_post'):
            with patch.object(Battle, 'line_ok', lambda b,u,l,c: False
                              if getattr(u.d, 'native_se', False) and line_kind(l) == kind else original(b,u,l,c)):
                with self.assertRaises(AssertionError):
                    self.check_local()

    def test_high_difficulty_native_effects(self):
        # Battle-start 75% is attached only to IsBoss; ALL attaches to both shadows too.
        b = self.night(level=18)
        self.assertTrue(b.gb.boss.has('피해량 증가율 스탯(무한 턴)'))
        self.assertTrue(all(not x.has('피해량 증가율 스탯(무한 턴)') for x in (b.foes[0], b.foes[2])))
        self.assertTrue(all(any('행동 게이지 10%p 감소' in ln.raw for ln in x.d.lines) for x in b.foes))
        boss = b.gb.boss
        ctx = Ctx(boss,boss,boss.d.skills['기본기'])
        ctx.targets,ctx.target = [b.allies[0]],b.allies[0]
        nova = next(ln for ln in boss.d.lines if '노바 포스 -2' in ln.raw)
        b.team_nova = 5
        b.run_line(boss,nova,ctx)
        self.assertEqual(b.team_nova,3)
        gauge = next(ln for ln in boss.d.lines if '행동 게이지 10%p 감소' in ln.raw)
        ctx.skill=Skill(dict(sl='기본기',n='시험 단일',ty='액티브',tg='적 단일',act='공격',cf=[100,0,0,0]))
        for x in b.allies:x.gauge=5000
        with patch.object(b,'roll_hit',return_value=True):
            b.run_line(boss,gauge,ctx)
        self.assertEqual([x.gauge for x in b.allies],[4000,5000,5000,5000])
        # Retaliation: independent buff objects, exact count 2, global-turn expiry.
        b = self.night(key='demoraigis_alpha',level=18)
        boss, actor = b.gb.boss,b.allies[0]
        lines = [ln for ln in boss.d.lines if '폭주 : 보복' in ln.raw]
        self.assertEqual(len(lines),2)
        ctx=Ctx(boss,actor,actor.d.skills['기본기'])
        ctx.targets,ctx.target,ctx.hit_victim=[boss],boss,boss
        with patch.object(b,'queue_add',wraps=b.queue_add) as queue:
            b.run_batch(boss,lines,ctx)
            self.assertEqual(queue.call_count,0)
            b.run_batch(boss,lines,ctx)
            self.assertEqual(queue.call_count,4)
            b.run_batch(boss,lines,ctx)
            self.assertEqual(queue.call_count,4)
        self.assertEqual(boss.stack('폭주 : 보복'),3)
        b._tick_any_turn()
        self.assertFalse(boss.has('폭주 : 보복'))
        clean = next(ln for ln in boss.d.lines if '효과 2개 해제' in ln.raw)
        for name in ('시험 약화1','시험 약화2','시험 약화3'):
            b.put_eff(boss,name,{},dur=3,cat='debuff',src=actor,fixed=False)
        b.run_line(boss,clean,Ctx(boss,boss,boss.d.skills['기본기']))
        self.assertEqual(sum(boss.has('시험 약화%d'%i) for i in (1,2,3)),1)
        for key in ('night_despair','demoraigis_alpha','carnelia'):
            r=api.simulate(PARTY,{'cosmo_raid':dict(boss=key,level=18)},dict(n_runs=1,seed=7,build='standard'))
            self.assertGreater(r['outcome']['progress'],0)
            self.assertFalse(r['unsupported']['static'])
            self.assertFalse(r['unsupported']['runtime'])

    def test_native_repeated_grant_and_se_order(self):
        b=self.night(key='carnelia')
        boss=b.gb.boss
        sk=boss.d.skills['궁극기']
        ln=next(ln for ln in boss.d.lines if ln.eff.get('times')==4)
        ctx=Ctx(boss,boss,sk)
        ctx.targets,ctx.target=[boss],boss
        with patch.object(b,'add_effect',wraps=b.add_effect) as add:
            state=b.rng.getstate()
            b.run_line(boss,ln,ctx)
            self.assertEqual(add.call_count,4)
            self.assertEqual(b.rng.getstate(),state)  # SELF 100% has no BuffRate lottery.
        self.assertEqual(boss.stack('안식을 위한 기도(해제불가)'),4)
        with patch.dict(ln.eff,repeat_buff=False):
            with patch.object(b,'add_effect',wraps=b.add_effect) as add:
                b.run_line(boss,ln,ctx)
                self.assertNotEqual(add.call_count,4)
        self.assertIn('hit_self',boss.d.client_sequential_events)

    def test_alpha_debuff_upper_bound_includes_zero(self):
        b = self.night(key='demoraigis_alpha')
        boss, actor = b.gb.boss, b.allies[0]
        ln = next(ln for ln in boss.d.lines if '자신 약화효과 개수 이하' in ln.raw)
        ctx = Ctx(actor, boss, actor.d.skills['기본기'])
        for count in (0, 1, 2):
            with patch.object(boss, 'n_harmful', return_value=count):
                before = boss.gauge
                b.run_line(boss, ln, ctx)
                self.assertEqual(boss.gauge - before, 2000 if count <= 1 else 0)
        params = [(k, v) for k, v in ln.params if k != '자신 약화효과 개수 이하']
        params += [('자신 약화효과 보유', '예'), ('효과 개수 이하', '1')]
        with patch.object(ln, 'params', params), patch.object(boss, 'n_harmful', return_value=0):
            before = boss.gauge
            b.run_line(boss, ln, ctx)
            self.assertNotEqual(boss.gauge - before, 2000)

    def test_stage_comparison_and_legacy(self):
        for key in ('demoraigis_alpha', 'carnelia'):
            native = C.build_waves(key)[0][0][0]
            stage = C.build_waves(key, adapter='stage')[0][0][0]
            self.assertEqual(native.stats, stage.stats)
            signature = lambda d: [(s.name,s.cf,s.ab,s.cd or 0,s.tg) for s in d.skills.values()]
            self.assertEqual(signature(native), signature(stage))
            self.assertEqual(len(native.lines), len(stage.lines))
            options = dict(n_runs=3,seed=7,build='standard')
            old = api.simulate(PARTY, {'cosmo_raid':dict(boss=key,adapter='stage')}, options)
            legacy = api.simulate(PARTY, {'cosmo_raid':dict(boss=key)},
                                  dict(options,rules_override={'client_se_27103103':False}))
            self.assertEqual(old['prog_runs'],legacy['prog_runs'])
            self.assertEqual(old['cosmo_raid']['score_runs'],legacy['cosmo_raid']['score_runs'])

    def test_night_actual_progress_actions_and_boss_kill(self):
        party = ['carmen','asherah-order-striker','gille','cristelle']
        r = api.simulate(party, {'cosmo_raid': {'boss':'night_despair'}},
                         {'n_runs':2,'seed':7,'build':'standard'})
        self.assertGreater(r['outcome']['progress'], 0)
        self.assertFalse(r['unsupported']['static'])
        self.assertFalse(r['unsupported']['runtime'])
        def live(**rules):
            b = self.night(spawn=False, party=party, **rules)
            records=[]
            original=b._apply_chain_amount
            def record(owner,victim,amount,true):
                if owner.side==1 and victim is b.gb.boss and true:
                    records.append(amount)
                return original(owner,victim,amount,true)
            with patch.object(b,'_apply_chain_amount',record):
                b.run()
            self.assertTrue(all(x.actions > 0 for x in b.foes))
            self.assertGreater(len(records), 0)
        live()
        with self.assertRaises(AssertionError):
            live(client_se_27103103=False)
        def kill(mode='boss_kill'):
            b = self.night()
            b.battle_mode=mode
            b.gb.boss.hp = 1
            self.attack(b, target=b.gb.boss)
            self.assertTrue(b.gb.boss.dead)
            self.assertTrue(all(x.dead for x in (b.foes[0],b.foes[2])))
            self.assertEqual(b.run().result, 'clear')
        kill()
        with self.assertRaises(AssertionError):
            kill('all_kill')

    def test_old_steps_and_data_identity(self):
        old = expand(json.loads((ROOT/'data/cosmo_seasons/1022.json').read_text(encoding='utf-8')))
        b = old['bosses'][0]
        self.assertNotIn('stage', b['steps'][0])
        self.assertEqual(C.step_row(b)['step'], 3)
        self.assertEqual(C.step_row(b, 2)['stage'], 2)
        sparse = copy.deepcopy(b)
        sparse['steps'] = [dict(b['steps'][0], step=7), dict(b['steps'][2], step=11)]
        self.assertEqual(C.step_row(sparse, 7)['step'], 7)
        with self.assertRaises(ValueError):
            C.step_row(sparse, 1)
        donor = self.g['bosses'][0]
        with patch('battlesim.starsavior.foe.stage_waves') as stage:
            stage.return_value = (None, [[unittest.mock.Mock(immune=['면역'])]])
            self.assertEqual(C._donor_immune(dict(key='synthetic', immuneGroup=donor['immuneGroup']), str(ROOT)), ['면역'])
            self.assertEqual(stage.call_args.args[2], donor['name'] + ' 3단계')
        now = C.identity(C.data_path())
        C.use_data(ROOT/'data/cosmo_seasons/1023.json')
        self.assertNotEqual(now, C.identity(C.data_path()))

    def test_string_paths(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'local') as tmp:
            p = Path(tmp)
            (p/'hard').mkdir()
            old = p/'hard/STRING_COMMON.json'
            old.write_text('[]', encoding='utf-8')
            self.assertEqual(common_strings_path(p), old)
            new = p/'STRING_COMMON_KOR.json'
            new.write_text('[]', encoding='utf-8')
            self.assertEqual(common_strings_path(p), new)
            old.unlink()
            self.assertEqual(common_strings_path(p), new)

    def test_group_lock_and_validation(self):
        from tools.build_cosmo_raid import difficulty_rows, Changed
        steps = [{'step': 1, 'difficultyGroup': 100}]
        rows = [{'DifficultyGroupId': 100, 'Level': 1, 'IsStarChallengeLock': True},
                {'DifficultyGroupId': 100, 'Level': 2}]
        self.assertTrue(difficulty_rows(steps, rows)[2])
        with self.assertRaises(Changed):
            difficulty_rows(steps + [{'step': 2, 'difficultyGroup': 101}], rows)
        with self.assertRaises(Changed):
            difficulty_rows(steps, [dict(rows[0], Level=3)])

    @unittest.skipUnless(os.environ.get('COSMO1024_TABLES'), 'COSMO1024_TABLES not supplied')
    def test_client_tables_and_stage_mutations(self):
        from tools.build_cosmo_raid import build
        from tools.cosmo_client import CosmoMembers
        from tools.tables import rows
        folder = Path(os.environ['COSMO1024_TABLES'])
        _, bosses, _, _ = build(folder, 1024, '27103103')
        # 미공개 1065 대조 중 확인: 추출본·정규화 표의 스탯 열거 순서는 다를 수 있음.
        # ak는 스탯 ID로 조회하는 메타데이터이므로 행 순서만 정규화하고 값은 모두 비교함.
        expected = copy.deepcopy(self.g['bosses'])
        for source in (bosses, expected):
            for boss in source:
                for step in boss['steps']:
                    for wave in step['waves']:
                        for member in wave:
                            if 'ak' in member.get('definition', {}):
                                member['definition']['ak'].sort(key=lambda row: row[1])
        self.assertEqual(bosses, expected)
        client = CosmoMembers(folder)
        for b in bosses:
            if not b['steps'][0].get('clientEvidence'):
                continue
            r = next(r for r in rows(folder/'CLIENT_BATTLE_TEMPLET_RANKING_RAID.json') if r['BattleID'] == b['steps'][0]['battleId'])
            spawn = rows(folder/'plain'/r['BattleTempletFileName'].replace('.txt','.json'))['Waves'][0]['TeamBSpawnList']
            client.verify_stage(b['name'], 3, spawn)
            changed = copy.deepcopy(spawn)
            changed[0]['SpawnPosIndex'] = 4
            with self.assertRaises(ValueError):
                client.verify_stage(b['name'], 3, changed)
            skill = client.tb.skill[client.tb.units[spawn[0]['UnitStrId']]['m_listSkill'][0]]
            dt = client.tb.dt[skill['DTStrID']]
            with patch.dict(dt, AtkFactor=dt['AtkFactor'] + 100):
                with self.assertRaises(ValueError):
                    client.verify_stage(b['name'], 3, spawn)


if __name__ == '__main__':
    unittest.main()
