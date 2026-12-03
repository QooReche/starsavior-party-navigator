"""네트워크 없이 새 페이지 조각/상세 색인 계약 검사."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import fetch_sources as F
from tools.unwrap_ssd import unwrap


class FetchTest(unittest.TestCase):
    def test_legacy_and_assign(self):
        self.assertEqual(unwrap('window.__SSD.main={"x":1};'),{'x':1})
        self.assertEqual(unwrap('window.__SSD.main=Object.assign(window.__SSD.main||{},{"x":1});'),{'x':1})

    def fixture(self,uid=10):
        unit={'id':uid,'v':'기본','sk':[{'ef':['example']}]}
        meta={'units':[{'id':10,'v':'기본','_lt':True}],'uf':{'10|기본':['10','abc']},'dict':{},'topics':{},'rel':{},'stat':{}}
        html='<a href="units.html" data-tab="units">Units</a><script src="data/common.js"></script>'
        docs={F.DB+'units.html':'<script src="data/units.js"></script>',
              F.DB+'data/common.js':'window.__SSV=Object.assign(window.__SSV||{},{"foe":"abc"});',
              F.DB+'data/units.js':'window.__SSD.main=Object.assign(window.__SSD.main||{},'+json.dumps(meta)+');',
              F.DB+'data/u/10.js?v=abc':'M.units[0]='+json.dumps(unit)+';',
              F.DB+'data/foe.js?v=abc':'foe-data'}
        return html,docs

    def test_complete_detail(self):
        html,docs=self.fixture()
        with patch.object(F,'get',side_effect=docs.__getitem__):data,foe=F.split_databook(html)
        self.assertEqual(data['units'][0]['sk'][0]['ef'],['example'])
        self.assertEqual(foe,'foe-data')

    def test_wrong_detail_identity_rejected(self):
        html,docs=self.fixture(11)
        with patch.object(F,'get',side_effect=docs.__getitem__),self.assertRaisesRegex(ValueError,'색인 불일치'):
            F.split_databook(html)


if __name__=='__main__':unittest.main()
