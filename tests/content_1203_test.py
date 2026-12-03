"""12/03 content data: immunity consumption, language exports, shared category."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from battlesim.starsavior import foe as F
from tools.tables import jsonc, rows, client_strings, resolve_unit_immunity
from simkit import battle, unit
from battlesim.mc import Ctx
from battlesim.starsavior.parser import Line
from lacy_1203_test import definition


class ContentTest(unittest.TestCase):
    def test_cloister_cooldown_immunity(self):
        stages = json.loads((ROOT / 'data/foe_stages.json').read_text(encoding='utf8'))
        # Four changed placements must reach both the public view and real engine.
        for tab, floor in [('성간 회랑', 485), ('태양 회랑', 435), ('달 회랑', 435), ('별 회랑', 435)]:
            _, waves = F.stage_waves('clo', tab, 'FLOOR %d' % floor)
            boss = next(e for w in waves for e in w if e.name == '공허절멸자')
            self.assertIn('스킬 쿨타임 증가', boss.immune)
            view = next(s for c in stages['contents'] if c['key'] == 'clo'
                        for t in c['tabs'] if t['tab'] == tab for s in t['stages'] if s['name'] == 'FLOOR %d' % floor)
            self.assertEqual(set(next(e['immune'] for e in view['enemies'] if e['name'] == boss.name)), boss.immune)
            b = battle([unit('a')], [boss]); a, target = b.allies[0], b.foes[0]
            ctx = Ctx(a, target, a.d.skills['기본기']); ctx.target, ctx.targets = target, [target]
            target.cd = {slot: 0 for slot in target.d.skills}
            ln = Line('[스킬 사용 후] 스킬 대상에게 스킬 쿨타임 1턴 증가', '기본기', 'active')
            b.run_line(a, ln, ctx)
            self.assertTrue(target.cd)
            self.assertTrue(all(v == 0 for v in target.cd.values()))
            target.d.immune = set()
            b.run_line(a, ln, ctx)
            self.assertTrue(any(v > 0 for v in target.cd.values()))

    def test_immunity_mutation_detected(self):
        with patch.object(F, 'immune_names', lambda raw, ui, xi=None: [r['n'] for r in raw['u'][ui].get('im', [])]):
            result = unittest.TestResult()
            ContentTest('test_cloister_cooldown_immunity').run(result)
        self.assertTrue(result.failures)

    def test_signature_empty_and_variant_guards(self):
        raw = {'u': [dict(n='synthetic', b=[1], sk=[0], im=[{'n':'기절'}])],
               's': [{'n':'skill'}], 'x': [{'el':'태양'}, {'el':'달'}]}
        data = {'units': {'foe:0:0': {'signature': F.immunity_signature(raw, 0, 0), 'names': []}}}
        with patch.object(F.datafile, 'load', return_value=data):
            self.assertEqual(F.immune_names(raw, 0, 0), [])
            self.assertEqual(F.immune_names(raw, 0, 1), ['기절'])
            self.assertEqual(F.immune_names(raw, 0), ['기절'])
            raw['u'][0]['n'] = 'different'
            self.assertEqual(F.immune_names(raw, 0, 0), ['기절'])

    def test_language_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp); (t / 'hard').mkdir()
            def put(p, data):
                (t / p).write_text(json.dumps({'Data': data}), encoding='utf8')
            put('hard/STRING_COMMON.json', [{'Key':'name','Value':'old'}])
            self.assertEqual(client_strings(t)['name']['ko'], 'old')
            put('STRING_COMMON_KOR.json', [{'Keys':['name','alias'],'Value':'새 이름'}])
            put('hard/STRING_COMMON_ENG.json', [{'Key':'name','Value':'New'}, {'Key':'english_only','Value':'Only'}])
            self.assertEqual(rows(t / 'hard/STRING_COMMON.json')[0]['Value'], '새 이름')
            self.assertEqual(jsonc(t / 'hard/STRING_COMMON.json')['Data'][0]['Value'], '새 이름')
            self.assertEqual(rows(t / 'STRING_COMMON.json')[0]['Value'], '새 이름')
            self.assertEqual(client_strings(t)['alias']['ko'], '새 이름')
            self.assertEqual(client_strings(t)['name']['en'], 'New')
            self.assertIsNone(client_strings(t)['english_only']['ko'])

    def test_immunity_indirection(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / 'IMMUNE_INFO_TEMPLET.json').write_text(json.dumps({'Data': [dict(ImmuneInfoId=9, ImmuneGroupId=7)]}), encoding='utf8')
            self.assertEqual(resolve_unit_immunity(t / 'UNIT_TEMPLET_BASE2.json',
                             [dict(ImmuneInfoId=9, ImmuneGroupId=99)])[0]['ImmuneGroupId'], 7)
            with self.assertRaises(ValueError):
                resolve_unit_immunity(t / 'UNIT_TEMPLET_BASE2.json', [dict(ImmuneInfoId=8)])

    def test_both_lacy_forms_use_only_learned_potential(self):
        for key in ['lacy', 'lacy-sun-assassin']:
            plain, learned = definition(key), definition(key, [(11064, 1)])
            self.assertFalse(any('멈추지 않는 펜' in ln.raw for ln in plain.lines))
            self.assertTrue(any('멈추지 않는 펜' in ln.raw for ln in learned.lines))
            b = battle([learned], [unit('foe', hp=10**9)])
            a = b.allies[0]
            b.cast(a, a.d.skills['궁극기'], target=b.foes[0])
            self.assertEqual(a.stack('멈추지 않는 펜'), 1)
            self.assertFalse(b.unsup)


if __name__ == '__main__':
    unittest.main()
