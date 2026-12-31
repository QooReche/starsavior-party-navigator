"""1065: PC 클라 효과·이격 식별·습득 잠재력의 실행 회귀."""
import json
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from battlesim.api import _norm_party, simulate
from battlesim.mc import Battle, Ctx, support_report
from battlesim.starsavior import cosmo_raid
from battlesim.starsavior.data import get_db
from battlesim.starsavior.savior_ids import CLIENT_KEYS, PENDING_CLIENT_IDS, uid_resolver
from battlesim.starsavior.parser import Skill
from simkit import battle, unit

_KEEP = {'guard_1217':'legacy', 'penetration_1217':'legacy', 'gwen_shock_1231':'legacy'}
KEY=CLIENT_KEYS[1065]
MELODY='멜로디(해제불가)'

def definition(key=KEY, pots=(), level=10, passive=None):
    slots=dict(zip(('기본기','특수기','궁극기','고유 패시브'),('basic','special','ultimate','passive')))
    levels={slots[s['sl']]:min(level,s['mx']) for s in get_db().units[key]['sk'] if s['sl'] in slots}
    if passive is not None:levels['passive']=passive
    return _norm_party([dict(key=key,build='standard',myinfo_combat=dict(skills=levels,potentials=list(pots)))],
                       get_db(),'fixed','standard',{})[0][0]

def setup(pots=(), **kw):
    return battle([definition(pots=pots),unit('partner',skills=[dict(slot='궁극기',dm=100)])],
                  [unit('foe',hp=10**9,sa=50)],opts={'coop':False,'nova':False},**kw)

class CarneliaTest(unittest.TestCase):
    def test_public_identity(self):
        db=get_db();old,new=definition('carnelia'),definition()
        self.assertNotIn(1065,PENDING_CLIENT_IDS)
        self.assertNotIn('client_pending',db.units[KEY])
        self.assertEqual([db.units[k]['id'] for k in ('carnelia',KEY)],[1005,1065])
        self.assertEqual([db.units[k]['cc'] for k in ('carnelia',KEY)],[1005,1005])
        self.assertEqual(db.units[KEY]['a'],'달')
        self.assertEqual(db.units[KEY]['r'],'스트라이커')
        self.assertIn('나이트폴 이브',new.name)
        self.assertNotEqual(old.skills['기본기'].name,new.skills['기본기'].name)
        self.assertFalse(any(MELODY in ln.raw for ln in old.lines))
        self.assertEqual(support_report([old,new]),[])
        resolve=uid_resolver(json.loads((ROOT/'data/saviors_index.json').read_text(encoding='utf8')))
        self.assertEqual([resolve(k,'카넬리아') for k in ('carnelia',KEY)],[1005,1065])
        self.assertIsNone(resolve('unknown','카넬리아'))

    def test_start_cooldown_and_unlock(self):
        for level,cd in ((1,8),(10,8)):
            for passive in (0,1):
                d=definition(level=level,passive=passive)
                d.immune=['스킬 쿨타임 증가']  # 1065 시작 효과의 강제 적용을 검증함.
                b=battle([d],[unit('foe')]);a=b.allies[0]
                b.fire(a,'battle_start',Ctx(a,a,None))
                self.assertEqual(a.cd['궁극기'],cd if passive else 0)
        b=setup(mc={'carnelia_1065':False})
        b.fire(b.allies[0],'battle_start',Ctx(b.allies[0],b.allies[0],None))
        self.assertEqual(b.allies[0].cd['궁극기'],0)

    def test_special_and_turn_reset(self):
        b=setup();a,p=b.allies
        b.cast(a,a.d.skills['특수기'],target=b.foes[0])
        self.assertEqual(a.stack(MELODY),3)
        self.assertEqual(a.gauge,3000)
        b.cast(p,p.d.skills['궁극기'],target=b.foes[0])
        self.assertEqual(a.stack(MELODY),5)
        a.cd['궁극기']=6
        b.fire(a,'own_ts',Ctx(a,a,None))
        self.assertEqual(a.cd['궁극기'],0)
        self.assertEqual(a.stack(MELODY),0)
        self.assertFalse(b.unsup)

    def test_ally_hyper_target_types(self):
        for target,act,want in [('적 단일','공격',2),('반응 대상(적)','공격',2),('적 전체','공격',1),('자신','비공격',0),('아군 단일','공격',1)]:
            b=setup();a,p=b.allies
            sk=Skill(dict(sl='궁극기',n='조건 시험',ty='액티브',tg=target,act=act,cf=[100,0,0,0],cd=0))
            # 아군 1명처럼 단일이지만 적 대상 enum이 아닌 경계를 직접 검사함.
            ctx=Ctx(p,p,sk);ctx.target=b.foes[0];ctx.targets=[ctx.target];ctx.hit_targets=[ctx.target]
            b.fire_side(p,ctx,'ally_post')
            self.assertEqual(a.stack(MELODY),want,(target,act))
        b=setup();a=b.allies[0]
        b.cast(a,a.d.skills['궁극기'],target=b.foes[0])
        self.assertEqual(a.stack(MELODY),2)

    def test_no_attack_record_and_mutation(self):
        b=setup();a,p=b.allies
        ctx=Ctx(p,p,p.d.skills['궁극기']);ctx.targets=[b.foes[0]];ctx.target=b.foes[0]
        b.fire_side(p,ctx,'ally_post')
        self.assertEqual(a.stack(MELODY),0)
        # 회피도 클라의 타격 기록이며 시전 1회당 조건 하나에 1중첩임.
        ctx.hit_targets=[b.foes[0]];ctx.evaded={b.foes[0]}
        b.fire_side(p,ctx,'ally_post');self.assertEqual(a.stack(MELODY),2)

    def test_source_contract(self):
        from tools.runtime import static_path_or_none
        from tools.tables import table
        from tools.build_foe_clash import Tables, Unconvertible
        from tools.build_savior_client import SaviorConverter
        static=static_path_or_none()
        if static is None:self.skipTest('STARSAVIOR_STATIC 필요')
        unlock=[r for r in table(static,'LIMIT_BREAK_TEMPLET') if r['UnitId']==1065 and r.get('UniquePassiveSkillId')]
        self.assertEqual([(r['LimitGrade'],r['UniquePassiveSkillId']) for r in unlock],[(1,'NKM_UNIT_S_DRESS_LANTERN_UNIQUE_PASSIVE')])
        self.assertTrue(any(r['ArcanaId']==7106501 for r in table(static,'ARCANA_TEMPLET')))
        cv=SaviorConverter(Tables(static))
        start=next(r for r in cv.tb.se.values() if r.get('m_BuffStrID')=='BI_HYPER_COOL_TURN_UP_FORCE'
                   and r.get('SkillCoolturnUpValue')==0 and 'DRESS_LANTERN' in r['m_SEStrID'])
        self.assertIn('강제 적용',cv.convert(start['m_SEStrID'])['line'])
        with patch.dict(cv.tb.buff['BI_HYPER_COOL_TURN_UP_FORCE'],ForceApplyEffect=False):
            self.assertNotIn('강제 적용',cv.convert(start['m_SEStrID'])['line'])
        self.assertIn('단일 적 대상 유형: 예',cv.cond_text(10421,'NSEAT_SKILL_END'))
        cv.tb.cond[10421]['AfterAllyAttack']['UnrecognizedField']=True
        with self.assertRaises(Unconvertible):cv.cond_text(10421,'NSEAT_SKILL_END')
        for lv,want in ((1,6),(5,6),(6,5),(10,5)):
            self.assertEqual(definition(level=lv).skills['특수기'].cd,want)

    def test_original_savior_and_cosmo_results_unchanged(self):
        cases=[('d1008200010c1a007bf54946773a52f56e852b761a4144fd0a00e7478727b8b3',
                ['carnelia','lacy','gwen','amora'],{'stage':'clo/달 회랑/FLOOR 100'}),
               ('3732b25eeaede129a7ae75f4299d21f7d858612be6dabc02f7734e0ebf2c86d6',
                ['carnelia','lacy','gwen','amora'],{'stage':'clo/태양 회랑/FLOOR 250'}),
               ('75bc51a832bcfda1f4ff594824f08cd831436f67b4099a7aa8ac214f72573a97',
                ['wedding-carmen','bunny-charlotte','amora','tyria'],{'cosmo_raid':{'boss':'carnelia','level':6}})]
        # 시작 커밋 503457c에서 저장한 공개 standard 3판의 결과 해시. 새 값으로 갱신하지 않음.
        self.addCleanup(cosmo_raid.use_data, cosmo_raid._DATA_FILE)
        cosmo_raid.use_data(ROOT / 'data/cosmo_seasons/1024.json')
        self.assertEqual(cosmo_raid.load()['season']['id'], 1024)
        for want,party,enc in cases:
            for enabled in (False,True):
                r=simulate(party,enc,{'n_runs':3,'seed':7,'build':'standard','rules_override':{**_KEEP,'carnelia_1065':enabled}})
                sig={k:r[k] for k in ('outcome','per_unit')}
                self.assertEqual(hashlib.sha256(json.dumps(sig,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),want)

    def test_melody_cap_and_exact_consumption(self):
        b=setup();a,p=b.allies
        for _ in range(7):b.cast(p,p.d.skills['궁극기'],target=b.foes[0])
        self.assertEqual(a.stack(MELODY),10)
        b.fire(a,'own_ts',Ctx(a,a,None));self.assertEqual(a.stack(MELODY),5)
        a.cd['궁극기']=4
        b.fire(a,'own_ts',Ctx(a,a,None));self.assertEqual(a.stack(MELODY),0)
        self.assertEqual(a.cd['궁극기'],0)

    def test_nocturne_and_cooling(self):
        b=setup();a=b.allies[0]
        b.cast(a,a.d.skills['궁극기'],target=b.foes[0])
        self.assertEqual(a.stack('냉각'),1)
        self.assertTrue(a.has('녹턴'))
        self.assertAlmostEqual(a.mods()['cd'],.3)
        ctx=b.cast(a,a.d.skills['기본기'],target=b.foes[0])
        self.assertAlmostEqual(ctx.cd,.09)
        self.assertFalse(a.has('녹턴'))
        self.assertEqual(a.stack('냉각'),2)
        self.assertGreater(b.rule_hits['dispel_attack_names'],0)
        self.assertFalse(b.unsup)

    def test_passive_levels_and_cooling_scaling(self):
        for lv,atk,crit in ((1,0,.03),(2,.05,.03),(3,.10,.06),(4,.15,.09)):
            d=definition(passive=lv)
            self.assertAlmostEqual(d.passive['atkp'],atk)
            b=battle([d],[unit('foe',hp=10**9)],opts={'coop':False,'nova':False});a=b.allies[0]
            for stack in range(6):
                ctx=b.cast(a,a.d.skills['기본기'],target=b.foes[0])
                self.assertAlmostEqual(ctx.cd,stack*crit)
            self.assertEqual(a.stack('냉각'),5)

    def test_learned_potential_both_versions(self):
        for key in ('carnelia',KEY):
            for learned in (False,True):
                d=definition(key,pots=[(11065,1)] if learned else [])
                b=battle([d,unit('partner',skills=[dict(slot='궁극기',dm=100)])],[unit('foe',hp=10**9)],opts={'coop':False,'nova':False})
                a,p=b.allies
                b.cast(a,a.d.skills['궁극기'],target=b.foes[0])
                self.assertEqual(a.stack('삶의 감각'),0)
                for _ in range(6):b.cast(p,p.d.skills['궁극기'],target=b.foes[0])
                self.assertEqual(a.stack('삶의 감각'),5 if learned else 0)
                self.assertFalse(b.unsup)
        arcs={a['id']:a for a in get_db().main['arcana']}
        self.assertEqual(arcs[7100501]['n'],'꽃들에게 죽음을')
        self.assertEqual((arcs[7106501]['n'],arcs[7106501]['tag']),('여명의 무도','체력'))
        self.assertEqual([p['id'] for p in arcs[7106501]['pt']],[11065])
        combat=json.loads((ROOT/'data/myinfo_combat.json').read_text(encoding='utf8'))
        self.assertEqual(combat['arcana_unique']['7106501'],dict(
            name='여명의 고동', arcanas={'7106501':'여명의 무도'}, status='journey'))
        self.assertNotIn('삶의 감각',[p['n'] for p in arcs[7100501]['pt']])

    def test_nova(self):
        for slot in ('기본기','특수기','궁극기'):
            outcomes=[]
            for enabled in (False,True):
                b=battle([definition()],[unit('foe',hp=10**9,sa=50)],mc={'manual_burst':'any_attack'},
                         opts={'coop':False,'nova':enabled,'nova_policy':'manual','nova_pool':'team'})
                a=b.allies[0];b.nova_add(a,4);ctx=b.cast(a,a.d.skills[slot],target=b.foes[0])
                outcomes.append((a.dmg,b.foes[0].sa,sum(b.nova_bursts.values())))
                self.assertFalse(b.unsup)
            self.assertGreater(outcomes[1][0],outcomes[0][0])
            self.assertEqual(outcomes[1][1],outcomes[0][1]-1)
            self.assertEqual(outcomes[1][2],1)

    def test_live_party(self):
        party=[dict(key=k,build='standard',myinfo_combat={'potentials':[[11065,1]]} if k==KEY else {})
               for k in ('carnelia',KEY,'gwen','amora')]
        hits={'passive':0,'potential':0};original=Battle.exec_line
        def record(b,owner,ln,ctx):
            before=(owner.stack(MELODY),owner.stack('삶의 감각'))
            result=original(b,owner,ln,ctx)
            if owner.key==KEY:
                if ln.slot=='고유 패시브' and owner.stack(MELODY)>before[0]:hits['passive']+=1
                if ln.slot=='잠재력' and owner.stack('삶의 감각')>before[1]:hits['potential']+=1
            return result
        with patch.object(Battle,'exec_line',record):
            r=simulate(party,{'stage':'clo/달 회랑/FLOOR 100'},{'n_runs':1,'seed':7})
        self.assertGreater(r['prog_runs'][0],0)
        for name in ('카넬리아#0','카넬리아 · 나이트폴 이브#1'):
            self.assertGreater(r['per_unit'][name]['actions'],0)
        self.assertFalse(r['unsupported']['runtime'])
        self.assertGreater(hits['passive'],0)
        self.assertGreater(hits['potential'],0)

    def test_mutations(self):
        original=Battle.exec_line
        for kind,check in [('gauge','test_special_and_turn_reset'),('buff','test_ally_hyper_target_types'),('local','test_passive_levels_and_cooling_scaling'),('5중첩 감소','test_melody_cap_and_exact_consumption'),('삶의 감각','test_live_party'),('녹턴','test_nocturne_and_cooling'),('쿨타임 0턴 증가','test_start_cooldown_and_unlock')]:
            def disabled(b,owner,ln,ctx,kind=kind):
                if ln.eff['kind']!=kind and kind not in ln.raw:return original(b,owner,ln,ctx)
            with patch.object(Battle,'exec_line',disabled):
                result=unittest.TestResult();CarneliaTest(check).run(result)
            self.assertTrue(result.failures,(kind,result.errors))

if __name__=='__main__':unittest.main()
