"""가이드 키 변경과 데이터북에 재등장한 클라 스테이지의 우선순위."""
import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import build_savior_client as client
from battlesim.starsavior.foe import merge_extra


class OverlayTest(unittest.TestCase):
    def test_mapping_migration_and_real_recommendation(self):
        book={'units':[dict(id=1064,n='레이시',ti='버터플라이 드림',g='SSR',r='어쌔신',a='태양')]}
        reco={'saviors':[dict(key='previous',clientUnitId=1064,guideStatus='DB 미반영')]}
        index={'1064':dict(key='previous',guideStatus='DB 미반영',profile={'portrait':'./verified.webp'})}
        with patch.dict(client.CLIENT_KEYS,{1064:'guide-new-key'},clear=True):
            client.merge_guide(book,reco,index)
            self.assertEqual([r['key'] for r in reco['saviors']],['guide-new-key'])
            self.assertEqual(index['1064']['key'],'guide-new-key')
            self.assertEqual(index['1064']['profile']['portrait'],'./verified.webp')
            reco['saviors'][0].pop('guideStatus')
            reco['saviors'][0]['slots']=['real guide recommendation']
            index['1064'].pop('guideStatus')
            before=copy.deepcopy((reco,index))
            client.merge_guide(book,reco,index)
            self.assertEqual((reco,index),before)

    def test_client_stage_wins_and_is_idempotent(self):
        def payload(native):
            return dict(s=[{'name':'client' if native else 'databook'}],x=[],
                u=[dict(sk=[0],**({'client_model':{'kind':'verified'}} if native else {}))],
                g=[dict(k='test',tabs=[dict(t='tab',s=[dict(n='stage',w=[[[0]]])])])],
                aux={'spawn':{'test|tab|stage':['client' if native else 'databook']}})
        raw,frag=payload(False),payload(True)
        original=copy.deepcopy(frag)
        self.assertTrue(merge_extra(raw,frag))
        stage=raw['g'][0]['tabs'][0]['s'][0]
        unit=raw['u'][stage['w'][0][0][0]]
        self.assertTrue(unit['client_model'])
        self.assertEqual(raw['s'][unit['sk'][0]]['name'],'client')
        self.assertEqual(raw['_extra_aux']['spawn']['test|tab|stage'],['client'])
        self.assertEqual(frag,original)
        before=copy.deepcopy(raw)
        self.assertFalse(merge_extra(raw,frag))
        self.assertEqual(raw,before)


if __name__=='__main__':unittest.main()
