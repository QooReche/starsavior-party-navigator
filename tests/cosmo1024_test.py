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
from battlesim.mc import Battle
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
        self.assertFalse(b['sim'])
        self.assertTrue(b['unsupported'])
        self.assertTrue(all(e.get('source') for e in b['unsupported']))
        with self.assertRaisesRegex(ValueError, '클라 효과 지원 미완료'):
            C.build_waves(b, 1, 0)
        # Adapter infrastructure only: do not run an incomplete boss encounter.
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
        self.assertEqual(bosses, self.g['bosses'])
        client = CosmoMembers(folder)
        for b in bosses:
            if not b['sim']:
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
