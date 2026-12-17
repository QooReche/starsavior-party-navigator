"""27103103: 고정 수호자·NormalHit 분리·본 타격 결과 보존."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from simkit import battle, unit, give
from battlesim.mc import Battle, Ctx
from tools.tables import rows, table


def setup(mode='client'):
    b = battle([unit('attacker', skills=[dict(slot='궁극기',dm=100,all=True)])],
               [unit('guard',df=0),unit('less',df=0),unit('target',df=0)],
               mc={'guard_1217':'legacy','guard_1203':mode,'toughness':'off'}, break_skill={'name':'행성 정화','level':1})
    give(b.foes[0],'수호',{'피해 분담(수호)':50})
    give(b.foes[1],'수호',{'피해 분담(수호)':20})
    return b


class GuardTest(unittest.TestCase):
    def test_aoe_separate_normal_and_preserve_evade(self):
        b=setup();a=b.allies[0];g=b.foes[0]
        with patch.object(b,'evade_rate',side_effect=lambda a,v,ctx: 1 if v is g else 0), patch.object(b,'final_dmg',wraps=b.final_dmg) as calc:
            b.cast(a,a.d.skills['궁극기'],target=g)
        calls=[c for c in calc.call_args_list if c.args[1] is g]
        self.assertEqual(len(calls),2)
        self.assertFalse(calls[-1].args[-1].evaded)
        self.assertFalse(calls[-1].args[4])
        self.assertTrue(g.hit_evaded)
        self.assertEqual(b.rule_hits['guard_1203_selection'],1)
        self.assertEqual(b.rule_hits['guard_1203_shared'],1)
        self.assertGreater(g.taken,0)

    def test_guard_selection_not_replaced_mid_attack(self):
        b=setup();a=b.allies[0];g,less,target=b.foes
        original=b.apply_damage
        def change(src,v,amount,kind,**kw):
            result=original(src,v,amount,kind,**kw)
            if v is less:
                g.eff.pop('수호',None);b.dirty(g)
            return result
        with patch.object(b,'apply_damage',side_effect=change),patch.object(b,'final_dmg',wraps=b.final_dmg) as calc:
            b.cast(a,a.d.skills['궁극기'],target=g)
        self.assertEqual(sum(c.args[1] is less for c in calc.call_args_list),1)
        self.assertEqual(b.rule_hits['guard_1203_selection'],1)
        self.assertEqual(b.rule_hits['guard_1203_shared'],1)

    def test_shared_preserves_prehit_stat_modifiers(self):
        b=setup();a=b.allies[0];g=b.foes[0]
        original=b.fire
        def reduce(owner,event,ctx):
            original(owner,event,ctx)
            if owner is g and event=='prehit_self':
                ctx.local[g]['red']=.2
                ctx.local[g]['defp']=.3
        with patch.object(b,'fire',side_effect=reduce),patch.object(b,'final_dmg',wraps=b.final_dmg) as calc:
            b.cast(a,a.d.skills['궁극기'],target=g)
        shared=[c for c in calc.call_args_list if c.args[1] is g][-1]
        self.assertEqual(shared.args[-1].local[g]['red'],.2)
        self.assertEqual(shared.args[-1].local[g]['defp'],.3)

    def test_untargeted_guard_is_not_added(self):
        b=setup();a=b.allies[0];g=b.foes[0]
        ctx=Ctx(a,a,a.d.skills['궁극기']);ctx.targets=b.foes[1:];ctx.target=ctx.targets[0]
        with patch.object(b,'strike',wraps=b.strike) as strike:
            b.deal(a,ctx)
        self.assertNotIn(g,[c.args[1] for c in strike.call_args_list])
        self.assertGreater(g.taken,0)
        self.assertEqual(b.rule_hits['guard_1203_shared'],0)

    def test_orbital_shared_bypasses_nullifier(self):
        outcomes={}
        for mode in ('client','legacy'):
            b=setup(mode);g=b.foes[0]
            give(g,'스킬 피해 무효',stacks=2)
            b.break_points=3;b._use_break_skill(b.allies[0])
            outcomes[mode]=g.taken
            self.assertEqual(g.stack('스킬 피해 무효'),1)
        self.assertGreater(outcomes['client'],0)
        self.assertEqual(outcomes['legacy'],0)

    def test_skill_shared_bypasses_nullifier_and_vampirism(self):
        b=setup();a=b.allies[0];g=b.foes[0]
        give(g,'스킬 피해 무효',stacks=2);give(a,'흡혈',{'피해 흡혈':20});a.hp=1
        with patch.object(b,'_vampirism_hit',wraps=b._vampirism_hit) as vamp:
            b.cast(a,a.d.skills['궁극기'],target=g)
        self.assertGreater(g.taken,0)
        self.assertEqual(g.stack('스킬 피해 무효'),1)
        calls=[c for c in vamp.call_args_list if c.args[1] is g]
        self.assertEqual(len(calls),1)
        self.assertGreater(calls[0].args[3],g.taken)

    def test_new_immunity_indirection_and_missing_id(self):
        (ROOT/'local').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'local') as folder:
            path=Path(folder);(path/'tables').mkdir();path=path/'tables'
            def put(name,data): (path/(name+'.json')).write_text(json.dumps({'Data':data}),encoding='utf8')
            put('UNIT_TEMPLET_BASE1',[{'ImmuneInfoId':17,'ImmuneGroupId':999}])
            put('IMMUNE_INFO_TEMPLET',[{'ImmuneInfoId':17,'ImmuneGroupId':42,'EffectGroupId':91}])
            put('IMMUNE_GROUP_TEMPLET',[{'ImmuneGroupId':42}])
            self.assertEqual(table(path.parent,'UNIT_TEMPLET_BASE1')[0]['ImmuneGroupId'],42)
            self.assertEqual(table(path.parent,'BUFF_IMMUNE_TEMPLET'),[{'ImmuneGroupId':42}])
            put('IMMUNE_INFO_TEMPLET',[])
            with self.assertRaises(ValueError):table(path.parent,'UNIT_TEMPLET_BASE1')

    def test_mutation_is_detected(self):
        with patch.object(Battle,'_shared_guard_hit',return_value=0):
            result=unittest.TestResult()
            GuardTest('test_aoe_separate_normal_and_preserve_evade').run(result)
        self.assertTrue(result.failures)
        with patch('tools.tables.resolve_unit_immunity',side_effect=lambda path,data:data):
            result=unittest.TestResult()
            GuardTest('test_new_immunity_indirection_and_missing_id').run(result)
        self.assertTrue(result.failures)


if __name__=='__main__':unittest.main()
