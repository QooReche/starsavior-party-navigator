"""3004 세라: 반응형 교체 스킬 「여흥은 여기까지」·패시브 중첩·쿨의 실행 회귀."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from battlesim.api import _norm_party, simulate
from battlesim.mc import Battle, Ctx, support_report
from battlesim.starsavior.data import get_db
from battlesim.starsavior.savior_ids import CLIENT_KEYS, PENDING_CLIENT_IDS
from battlesim.starsavior.parser import Line
from simkit import battle, unit

KEY=CLIENT_KEYS[3004]
TASTE,GAP,WAIT='남다른 취향(해제불가)','수상한 빈틈(해제불가)','궁극기2 대기 확인용 버프'
FIRST,SECOND='혼나기 딱 좋은 날','여흥은 여기까지'

def definition():
    return _norm_party([dict(key=KEY,build='standard')],get_db(),'fixed','standard',{})[0][0]

def setup():
    b=battle([definition(),unit('partner')],[unit('foe',hp=10**9,sa=50),unit('foe2',hp=10**9,sa=50)],
             opts={'coop':False,'nova':False})
    a=b.allies[0]
    b.fire(a,'battle_start',Ctx(a,a,None))
    return b,a,b.foes[0]

def hit(b,f,a):
    b.cast(f,f.d.skills['기본기'],target=a)

class SeraTest(unittest.TestCase):
    def test_public_identity(self):
        u=get_db().units[KEY]
        self.assertNotIn(3004,PENDING_CLIENT_IDS)
        self.assertEqual((u['id'],u['a'],u['r']),(3004,'별','디펜더'))
        self.assertEqual([s['sl'] for s in u['sk'] if s['n'] in (FIRST,SECOND)],['궁극기','변형 궁극기'])
        self.assertEqual(support_report([definition()]),[])

    def test_growth_defaults_marked(self):
        rows=json.loads((ROOT/'data/savior_reco.json').read_text(encoding='utf8'))['saviors']
        by={s['key']:s for s in rows}
        self.assertEqual(by[KEY]['guideStatus'],'DB 미반영')
        for f in ('statPriority','equipment','potential'):
            self.assertTrue(by[KEY][f]);self.assertEqual(by[KEY][f],by['hilde'][f])

    def test_reaction_fires_once_and_restores(self):
        b,a,f=setup()
        hit(b,f,a)
        self.assertEqual(f.taken,0)                      # 교체 전에는 발동하지 않음
        before=a.stack(GAP)
        b.cast(a,a.d.skills['궁극기'],target=a)
        self.assertEqual(a.skill_overrides['궁극기'].name,SECOND)
        self.assertEqual((a.eff[TASTE].dur,a.stack(WAIT)),(3,1))
        hit(b,f,a)
        self.assertTrue(all(x.taken>0 for x in b.foes))  # 적 전체
        self.assertEqual(a.skill_overrides['궁극기'].name,FIRST)
        self.assertEqual((a.stack(TASTE),a.stack(WAIT)),(0,0))
        self.assertEqual(a.stack(GAP)-before,10)         # 단일 피격 1+4, 발동 5
        self.assertEqual(a.cd['궁극기'],a.d.skills['궁극기'].cd)
        taken=f.taken
        hit(b,f,a)
        self.assertEqual(f.taken,taken)
        self.assertFalse(b.unsup)

    def test_reaction_needs_taste(self):
        b,a,f=setup()
        b.cast(a,a.d.skills['궁극기'],target=a)
        a.eff.pop(TASTE);b.dirty(a)
        hit(b,f,a)
        self.assertEqual(f.taken,0)

    def test_expiry_restores_on_any_turn(self):
        for who in ('own_ts','enemy_ts','ally_ts'):
            b,a,f=setup()
            b.cast(a,a.d.skills['궁극기'],target=a)
            b.fire(a,who,Ctx(a,a,None))
            self.assertEqual(a.skill_overrides['궁극기'].name,SECOND)  # 취향이 남아 있으면 유지
            a.eff.pop(TASTE);b.dirty(a);a.cd['궁극기']=0
            b.fire(a,who,Ctx(a,a,None))
            self.assertEqual(a.skill_overrides['궁극기'].name,FIRST,who)
            self.assertEqual((a.stack(WAIT),a.cd['궁극기']),(0,a.d.skills['궁극기'].cd),who)

    def test_stack_cap_bonus(self):
        dealt=[]
        for stacks in (44,45):                            # 단일 피격 5중첩이 먼저 쌓여 49 / 50
            b,a,f=setup()
            b.cast(a,a.d.skills['궁극기'],target=a)
            five=next(ln.eff for ln in a.d.client_named_skills[SECOND].semantic_lines if ln.eff.get('name')==GAP)
            b.apply_buff(a,dict(five,times=stacks),Ctx(a,a,None))
            self.assertEqual(a.stack(GAP),stacks)
            hit(b,f,a)
            dealt.append(f.taken)
        self.assertGreater(dealt[0],0)
        self.assertGreater(dealt[1]/dealt[0],1.5)         # 2%p 가 아니라 50중첩 조건의 +200%

    def test_booked_after_attacker_skill_end(self):
        b,a,f=setup()
        b.cast(a,a.d.skills['궁극기'],target=a)
        order=[];own,react=b.run_own,b._react
        b.run_own=lambda u,ctx,kind:(order.append((u.name,kind)),own(u,ctx,kind))[1]
        b._react=lambda o,ts,t,fixed=None:(order.append(('예약',t)),react(o,ts,t,fixed))[1]
        hit(b,f,a)
        self.assertLess(order.index(('foe','own_post')),order.index(('예약',None)))

    def test_dead_attacker_does_not_cancel(self):
        b,a,f=setup()
        b.cast(a,a.d.skills['궁극기'],target=a)
        b._react_q,b._react_seen=[],set()
        hit(b,f,a)
        self.assertEqual(len(b._react_q),1)
        f.hp,f.dead=0,True                               # 실행 전 반격으로 공격자가 쓰러진 경우
        b._run_reactions()
        self.assertGreater(b.foes[1].taken,0)
        self.assertEqual(a.skill_overrides['궁극기'].name,FIRST)

    def test_cooldown_up_capped_by_swapped_skill(self):
        b,a,f=setup()
        b.cast(a,a.d.skills['궁극기'],target=a)
        ln=Line('[스킬 사용 후] 적 전체에게 스킬 쿨타임 1턴 증가','기본기','active')
        b.run_line(f,ln,Ctx(f,f,f.d.skills['기본기']))
        self.assertGreater(a.cd['특수기'],0)              # 효과는 실제로 적용됨
        self.assertEqual(a.cd['궁극기'],0)
        hit(b,f,a)
        self.assertGreater(f.taken,0)

    def test_real_stage_reaction(self):
        fired=[];cast=Battle.trigger_cast
        def spy(b,owner,sk,target=None,**kw):
            ctx=cast(b,owner,sk,target,**kw)
            if sk.name==SECOND and ctx is not None and ctx.hit_targets:fired.append(kw.get('via'))
            return ctx
        with patch.object(Battle,'trigger_cast',spy):
            r=simulate([dict(key=k,build='standard') for k in (KEY,'lacy','gwen','amora')],
                       {'stage':'clo/달 회랑/FLOOR 100'},dict(seed=7,n_runs=4,build='standard'))
        self.assertGreater(min(r['prog_runs']),0)
        self.assertIn('reaction',fired)                  # 예약이 아니라 실제 시전·타격

    def test_myinfo_levels(self):
        d=_norm_party([dict(key=KEY,build='standard',myinfo_combat=dict(
            skills=dict(basic=1,special=1,ultimate=1,passive=1),potentials=[]))],get_db(),'fixed','standard',{})[0][0]
        self.assertFalse(d.trigger_skills['궁극기'].cd)
        self.assertEqual(d.skills['궁극기'].cd,2)

if __name__=='__main__':
    unittest.main()
