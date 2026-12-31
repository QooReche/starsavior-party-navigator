"""등록 구원자를 PC 표에서 생성한다(미공개는 PENDING_CLIENT_IDS로 명시).

원문 행을 복사하지 않고 기존 효과 줄/수치 스키마로 변환한다. 미해석 SE는
즉시 실패한다. 가이드의 추천 세팅/이미지는 만들어 내지 않는다.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from battlesim.fileio import atomic_json
from battlesim.starsavior.savior_ids import CLIENT_KEYS, PENDING_CLIENT_IDS
from tools.tables import table
from tools.runtime import static_path
from tools.build_growth import STAT
from tools.build_foe_clash import Tables, clean_markup, ELEM, ROLE, ATTACK_KIND, fnum
from tools.potential_catalog import PotentialConverter


class SaviorConverter(PotentialConverter):
    phases = {**PotentialConverter.phases, 'NSEAT_INSTANT': '즉시'}
    stat_labels = {**PotentialConverter.stat_labels,
                   **{f'NST_RATE_DAMAGE_UP_ADJUST_{k}': f'vs {v} 속성 피해 증가'
                      for k, v in [('SUN', '태양'), ('MOON', '달'), ('STAR', '별'), ('ORDER', '질서'), ('CHAOS', '혼돈')]}}

    def convert(self, sid):
        item = super().convert(sid)
        row = self.tb.se[sid]
        if row.get('LevelBuffDecrease') and row.get('RepeatBuffCount', 1) > 1:
            count = row['RepeatBuffCount']
            item['line'] = item['line'].replace('1중첩 감소', f'{count}중첩 감소').replace(' {%d회 부여}' % count, '')
        return item

    def cond_text(self, cid, phase_type):
        row = self.tb.cond[cid]
        head = next(k for k in row if k != 'Id')
        body = dict(row[head])
        self.cond_buffs = []
        titles = {'AfterAllyAction': '아군 행동 후', 'AfterAllyAttack': '아군 공격 후', 'OnAllyTurnStart': '아군 턴 시작 시',
                  'AfterMyAttack': '내 공격 후', 'OnMyTurnStart': '내 턴 시작 시', 'OnEnemyTurnStart': '적 턴 시작 시'}
        if head == 'MyEffectiveDamageStart' and 'IsSingleEnemyTargetType' in body:
            titles[head] = '내가 피해를 받기 직전'
        if head not in titles:
            return super().cond_text(cid, phase_type)
        parts = []
        if head == 'AfterAllyAttack':
            parts.append('타격 기록 존재: 예')
        if 'IncludeSelf' in body:
            if body.pop('IncludeSelf'):
                parts.append('자신 포함: 예')
        if 'IsSingleEnemyTargetType' in body:
            if body.pop('IsSingleEnemyTargetType') is not True:
                raise ValueError(f'{cid}: IsSingleEnemyTargetType=false 변환 필요')
            parts.append('단일 적 대상 유형: 예')
        if 'SkillIndex' in body:
            parts.append('사용 스킬: ' + {'NSI_SKILL_1_ATTACK':'기본기','NSI_SKILL_2_SPECIAL':'특수기','NSI_SKILL_3_HYPER':'궁극기'}[body.pop('SkillIndex')])
        for k, label in [('SelfBuffStrId','자신이 보유'),('NotSelfBuffStrId','자신이 미보유')]:
            if k in body:
                ids = body.pop(k)
                self.cond_buffs.extend(ids)
                parts.append(label + ': ' + ', '.join(self.tb.buff_name(b) for b in ids))
        for k,label in [('SelfBuffLevelCount','중첩수'),('SelfBuffLevelCountOver','중첩수 이상')]:
            if k in body:
                parts.append(f'{label}: {body.pop(k)}')
        if body:
            return super().cond_text(cid, phase_type)
        return titles[head] + (' [' + '; '.join(parts) + ']' if parts else '')

    def target_head(self, row):
        if row.get('m_BuffTargetType') == 'NSETT_AUTO_ALLY_ONE' and self.tb.auto_target.get(row.get('AutoTargetId')) == {'IsLowHpRate':True,'IsLowMaxHp':True}:
            return '아군 1명(자동 지정)'
        return super().target_head(row)

    def _convert(self, sid):
        row = self.tb.se[sid]
        buff = self.tb.buff[row['m_BuffStrID']]
        phase = self.phases[row['m_Condition']['m_ActiveType']]
        self.cond_buffs = []
        head = f'[{phase}]'
        if row.get('SkillConditionId'):
            head += ' (조건: ' + self.cond_text(row['SkillConditionId'], row['m_Condition']['m_ActiveType']) + ')'
        who = self.target_head(row) + '에게'
        body = None
        if row['m_BuffStrID'] == 'BI_EXTRA_TURN':
            body = '〈추가 턴〉 (0턴)'
        elif buff.get('SkillCoolturnDown') and row.get('SkillCoolturnDownValue') == 0:
            body = '〈궁극기 쿨타임 초기화〉 (0턴)'
        elif buff.get('SkillCoolturnDown') and not buff.get('SkillCoolturnType') and row.get('SkillCoolturnDownValue'):
            # 칸 미지정 = 쿨타임이 있는 모든 칸(NKM:5100-5111).
            body = '스킬 쿨타임 %d턴 감소' % row['SkillCoolturnDownValue']
        elif buff.get('SkillCoolturnUp') and row.get('SkillCoolturnUpValue') == 0 and buff.get('SkillCoolturnType') == 'NSI_SKILL_3_HYPER':
            body = '궁극기 쿨타임 0턴 증가' + (' {강제 적용}' if buff.get('ForceApplyEffect') else '')
        elif buff.get('ChangeSkill'):
            body = '스킬 교체: 「%s」 → 「%s」' % tuple(self.tb.ko(self.tb.skill[row[k]]['m_SkillName']) for k in ('BeforeChangeSkillStrId','AfterChangeSkillStrId'))
        elif row['m_BuffStrID'] == 'BI_NOVA_BURST_DAMAGE_UP':
            body = '〈피해량 증가율 스탯〉 (피해 증가 +%s%%) {해제 불가}' % fnum(self.stats_of(row)[0][2]/100)
        elif row['m_BuffStrID'] == 'BI_STAT_NST_SUPER_ARMOR_TRUE_DAMAGE':
            body = '능력치 보정 강인도 고정 피해 +%s {이번 스킬에만 적용}' % row['Stats'][0]['NKM_STAT_TYPE_VALUE']
        elif row['m_BuffStrID'] == 'BI_STAT_NST_RATE_CRITICAL_DAMAGE':
            body = '능력치 보정 치명타 피해 +%s%% {이번 스킬에만 적용}' % fnum(self.stats_of(row)[0][2]/100)
        elif row['m_BuffStrID'] == 'BI_HEAL' and row.get('HealTargetType') == 'NSETT_SELF' and row.get('HealStatType') == 'NST_ATK':
            body = '회복 = 자신 공격력×%s%%' % fnum(row['HealRate']/100)
        if body is not None:
            return dict(line=f'{head} {who} {body}', gl=None, collapse='none',kind='instant',se=sid)
        return super()._convert(sid)


def build(static, book):
    tb = Tables(static)
    for name in ('SE_TEMPLET_NOVA_BURST',):
        tb.se.update((r['m_SEStrID'], r) for r in table(static,name))
    cv = SaviorConverter(tb)
    stats = {r['m_StatStrID']:r for r in table(static,'UNIT_STAT_TEMPLET1')}
    grows = {r['StatAddPerLevelStrID']:r['StatAddPerLevelData'] for r in table(static,'STAT_ADD_PER_LEVEL1')}
    stat_keys = {**STAT,'NST_RATE_DEFINITE_EFFECT_EVADE':'der','NST_SUPER_ARMOR':'sa'}
    for uid,key in CLIENT_KEYS.items():
        unit = next(r for r in tb.units.values() if r['m_UnitID']==uid)
        # 공개 배너 확인 전인 미공개 ID는 PENDING_CLIENT_IDS로 구분함.
        skills=[]
        listed=list(zip(('기본기','특수기','궁극기','고유 패시브'),unit['m_listSkill']))
        # 교체 스킬(BI_CHANGE_SKILL): m_listSkill 에 없고 효과 줄이 가리킴. 기존 관례대로 «변형 <칸>»·«트리거»로 싣고 엔진이 교체 상태를 관리함.
        for slot,sid in list(listed):
            for lv in tb.level[tb.skill[sid]['SkillLevelGroup']]:
                for seid in lv.get('SkillLevelSE',[]):
                    after=tb.se[seid].get('AfterChangeSkillStrId')
                    if after and after not in [s for _,s in listed]:
                        if tb.skill[after]['m_NKM_SKILL_TYPE']!='NST_REACT':
                            raise ValueError(f'{after}: 반응형이 아닌 교체 스킬은 변환 확인 필요')
                        listed.insert(len(listed)-1,('변형 '+slot,after))
        for slot,sid in listed:
            sk=tb.skill[sid]
            react=sk['m_NKM_SKILL_TYPE']=='NST_REACT'
            lvs=sorted(tb.level[sk['SkillLevelGroup']],key=lambda r:r['SkillLevelValue'])
            active={}; lines=[]; line_sets=[]; indices=[]; desc=[]; desc_idx=[]; cds=[]; lvout=[]; gl={}
            cd=sk.get('m_CoolTurn',0)
            for lv in lvs:
                changes=[]
                for seid in lv.get('SkillLevelSE',[]):
                    se=tb.se[seid]; item=cv.convert(seid)
                    active[se.get('SEGroupID',seid)]=item['line']
                    changes.append(item['line'])
                    if item['gl']:gl[item['gl']['n']]=item['gl']
                for stat in lv.get('SkillLevelStat',[]):
                    name=stat['SkillLevelStatType']
                    mode='RATE' if 'SkillLevelStatRate' in stat else 'VALUE'
                    value=stat.get('SkillLevelStatRate',stat.get('SkillLevelStatValue',0))
                    line='[상시] 능력치: '+cv.props_text([(name,mode,value)])
                    active[('stat',name)]=line
                    changes.append(line)
                cd-=lv.get('SkillLevelCoolTurnReduce',0);cds.append(cd)
                text=clean_markup(tb.ko(lv.get('SkillLevelDesc'))) or (desc[-1] if desc else '')
                if text not in desc:desc.append(text)
                desc_idx.append(desc.index(text))
                for line in active.values():
                    if line not in lines:lines.append(line)
                current=[lines.index(s) for s in active.values()]
                if current not in line_sets:line_sets.append(current)
                indices.append(line_sets.index(current))
                lvout.append([lv['SkillLevelValue'],tb.ko(lv.get('SkillLevelName')) or '',changes])
            target={'NSTT_ENEMY_ONE':'적 단일','NSTT_ENEMY_ALL':'적 전체','NSTT_MYSELF':'자신','NSTT_INVALID':'-'}[sk['m_TARGET_TYPE']]
            s=dict(sl=slot,n=tb.ko(sk['m_SkillName']),ty='패시브' if slot=='고유 패시브' else '트리거' if react else '액티브',tg=target,
                   act='공격' if sk['SkillActionType']=='SAT_ATTACK' else '비공격',mx=len(lvs),d1=desc[0],ef=list(active.values()),
                   lv=lvout,L=dict(d=desc,di=desc_idx,ln=lines,e=line_sets,ei=indices),gl=list(gl.values()),wn=[])
            if sk.get('m_CoolTurn'):s.update(cd=sk['m_CoolTurn'],cdm=cd);s['L']['cd']=cds
            for src,dst in [('GetNovaForceValue','nv'),('SuperArmorBreakValue','ab')]:
                if sk.get(src):s[dst]=sk[src]
            if sk.get('DTStrID'):
                dt=tb.dt[sk['DTStrID']]
                s['cf']=[dt.get(n,0) for n in ('AtkFactor','HpFactor','DefFactor','SpeedFactor')]
                s['dm']=' + '.join('%s×%s%%'%(n,fnum(f/100)) for n,f in zip(('공격력','생명력','방어력','속도'),s['cf']) if f)
            if react:
                s['react_cond']=sk['ReactConditionID'] and cv.cond_text(sk['ReactConditionID'],'NSEAT_DAMAGE_END')
                s['reset_cd']=sk.get('ChangeSkillType')=='CST_RESET_COOL_TURN'
            skills.append(s)
        tpl=stats[unit['m_StatStrID']]
        base={stat_keys[k]:v for k,v in tpl['m_StatData'].items() if k in stat_keys}
        grow={stat_keys[k]:v for k,v in grows[tpl['m_StatAddPerLevelStrID']].items() if k in stat_keys}
        book['stat']['tmpl'][unit['m_StatStrID']]=dict(g=unit['UnitGrade'],role=ROLE[unit['m_NKM_UNIT_ROLE_TYPE']],type='일반',base=base,grow=grow)
        book['stat']['units'][str(uid)]={'sid':unit['m_StatStrID']}
        res=sorted((r for r in table(static,'RESONANCE_TEMPLET') if r['UnitId']==uid),key=lambda r:r['ResonanceGrade'])
        book['stat']['res'][str(uid)]=[[r['UnlockLevel'],[[STAT[s['StatType']],s['StatValue']] for s in r['StatData']]] for r in res]
        nova=next(r for r in table(static,'NOVA_BURST_TEMPLET') if r['NovaBurstID']==uid)
        nb={}
        for field,label in [('Instant','발동 즉시'),('Attack','기본기 사용 시'),('Special','특수기 사용 시'),('Hyper','궁극기 사용 시')]:
            nb[label]=[cv.convert(s)['line'] for s in nova.get(field+'NovaBurstSe',[])]
        nb['desc']={label:clean_markup(tb.ko(nova.get(field+'NovaBurstDesc'))) for field,label in [('Attack','기본기'),('Special','특수기'),('Hyper','궁극기')]}
        nb['hl']={'NSI_SKILL_1_ATTACK':'기본기','NSI_SKILL_2_SPECIAL':'특수기','NSI_SKILL_3_HYPER':'궁극기'}[nova['HighlightSkillIndex']]
        u=dict(id=uid,n=tb.ko(unit['m_UnitNameString']),ti=tb.ko(unit['m_UnitTitleString']),g=unit['UnitGrade'],
               r=ROLE[unit['m_NKM_UNIT_ROLE_TYPE']],a=ELEM[unit['NKM_UNIT_ADJUST_TYPE']],k={**ATTACK_KIND,'UAT_SPIRIT':'정신'}[unit['UnitAttackTagType']],
               v='기본',cc=unit['CharacterCategoryNum'],nm=False,st=[],sk=skills,nb=nb,bk=str(uid))
        u['client_display_name'] = u['n'] + ' · ' + u['ti']
        if uid in PENDING_CLIENT_IDS:
            u['client_pending'] = True
        book['units']=[r for r in book['units'] if r['id']!=uid]+[u]
        book['rel']['u'][str(uid)]={'t':'A'}
    # 12/03 신규 잠재력 두 행. 구원자 공개 목록과 별개이며 실제 습득 ID로만 적용한다.
    tb.se.update((r['m_SEStrID'], r) for r in table(static,'SE_TEMPLET_POTEN'))
    pc = PotentialConverter(tb)
    for pot in table(static,'SE_POTENTIAL_TEMPLET'):
        if pot['PotenId'] not in (11064,11065):
            continue
        levels=[]
        for row in table(static,'POTENTIAL_LEVEL_GROUP_TEMPLET'):
            if row['PotenLevelGroupId'] != pot['PotenLevelGroupId']:
                continue
            lines=[pc.convert(s)['line'] for s in row.get('PotenLevelSe',[])]
            stats=[(s['PotenLevelStatType'],'RATE' if 'PotenLevelStatRate' in s else 'VALUE',
                    s.get('PotenLevelStatRate',s.get('PotenLevelStatValue',0))) for s in row.get('PotenLevelStat',[])]
            if stats:lines.insert(0,'능력치: '+pc.props_text(stats))
            levels.append([row['PotenLevelValue'],row.get('PotenLevelUpReqPP',0),1,
                           clean_markup(tb.ko(row['PotenLevelDesc'])),lines])
        entry=dict(id=pot['PotenId'],n=tb.ko(pot['PotenName']),cat='고유',
                   d=clean_markup(tb.ko(pot['PotenDesc'])),role='전용',wcc=pot['CharacterCategoryNum'],lv=levels)
        book['dict']['pot']=[p for p in book['dict']['pot'] if p['id']!=pot['PotenId']]+[entry]
    # 27438453 T/CLIENT_JOURNEY_EVENT_TEMPLET:17988-17995,18039-18046
    # → CLIENT_JOURNEY_REWARD_TEMPLET:6411-6413,6425-6427. 여정 보상은 static 배포 표에서 제외됨.
    events = table(static, 'ARCANA_EVENT_GROUP_TEMPLET')
    arcanas = {a['ArcanaId']: a for a in table(static, 'ARCANA_TEMPLET')}
    for aid, event, pid in ((7106401, 710640103, 11064), (7106501, 710650103, 11065),
                            # 27790297 JOURNEY_EVENT 730040103 성공 보상 300040 → RT_SE_POTEN 30004 «강인한 의지»(기존 디펜더 잠재력).
                            (7300401, 730040103, 30004)):
        arcana = arcanas[aid]
        if not any(e['ArcanaEventGroupId'] == arcana['ArcanaEventGroupId'] and
                   e['JourneyEventGroupId'] == event for e in events):
            raise ValueError(f'{aid}: 여정 보상 이벤트 {event} 연결 확인 필요')
        pot = next(p for p in book['dict']['pot'] if p['id'] == pid)
        entry = dict(id=aid, c=tb.ko(arcana['ArcanaTitle']), n=tb.ko(arcana['ArcanaName']),
                     g=arcana['ArcanaGrade'], cc=arcana['CharacterCategoryNum'],
                     tag={'JST_POWER':'힘', 'JST_HEALTH':'체력'}[arcana['ArcanaTag']],
                     cls={'ACT_SAVIOR':'구원자 전용', 'NURT_DEFENDER':'디펜더'}[arcana['ArcanaClassTag']], pt=[pot])
        book['arcana'] = [a for a in book['arcana'] if a['id'] != aid] + [entry]
    return book


def merge_guide(book, reco, index):
    """클라 ID로 임시 가이드 행을 갱신하고 실제 가이드 추천은 보존한다."""
    for uid,key in CLIENT_KEYS.items():
        u=next(u for u in book['units'] if u['id']==uid)
        prior_key=index.get(str(uid),{}).get('key')
        is_old=lambda r:r.get('guideStatus') and (r.get('clientUnitId')==uid or r['key']==prior_key)
        old=next((r for r in reco['saviors'] if is_old(r)),None)
        # 12/18: 가이드가 세팅 «미정»인 구원자는 가이드 사이트 기본 구성을 임시로 채워 두므로(사용자 지시) 자리표시를 다시 만들 때 그 값을 보존함
        carried={f:old[f] for f in ('affiliation','slots','alternatives','potential','statPriority','equipment')} if old and (old.get('slots') or old.get('equipment')) else {}
        reco['saviors']=[r for r in reco['saviors'] if not is_old(r)]
        if not any(r['key']==key for r in reco['saviors']):
            element = {'태양':'sun','달':'moon','별':'star','질서':'order','혼돈':'chaos'}[u['a']]
            reco['saviors'].append(dict(dict(key=key,name=u['n'],subtitle=u['ti'],grade=u['g'],element=element,className=u['r'],
                                       affiliation='',slots=[],alternatives=[],potential='',statPriority=[],equipment={},guideStatus='DB 미반영',clientUnitId=uid),**carried))
        if str(uid) not in index or index[str(uid)].get('guideStatus'):
            images={k:v for k,v in index.get(str(uid),{}).get('profile',{}).items() if k in ('portrait','illustration')}
            index[str(uid)]=dict(key=key,id=uid,slug=key,profile=dict(name=u['n'],subtitle=u['ti'],grade=u['g'],element=u['a'],className=u['r'],**images),guideStatus='DB 미반영')


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--static',type=Path);args=ap.parse_args()
    path=ROOT/'rawdata/databook_main.json'
    book=build(static_path(args.static),json.loads(path.read_text(encoding='utf-8')))
    atomic_json(path,book)
    reco_path=ROOT/'data/savior_reco.json';index_path=ROOT/'data/saviors_index.json'
    reco=json.loads(reco_path.read_text(encoding='utf-8'));index=json.loads(index_path.read_text(encoding='utf-8'))
    merge_guide(book,reco,index)
    atomic_json(reco_path,reco);atomic_json(index_path,index,indent=2)
    print('client saviors:',CLIENT_KEYS)

if __name__=='__main__':main()
