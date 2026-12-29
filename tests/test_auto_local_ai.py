import os
import unittest
from unittest.mock import patch

from server import auth, storage
from test_shared_library import session, project


class AutomaticLocalAI(unittest.TestCase):
    def test_managed_mode_enables_both_existing_false_settings_only_for_local_owner(self):
        p={'localPlanner':False,'localExcerpt':False}
        with patch.dict(os.environ,{'BIS_AUTO_LOCAL_AI':'1'}),patch.object(auth,'MODE','demo'):
            self.assertTrue(storage.local_ai_managed())
            self.assertEqual(storage.apply_local_ai_policy(p.copy()),{'localPlanner':True,'localExcerpt':True})
        with patch.dict(os.environ,{'BIS_AUTO_LOCAL_AI':'1'}),patch.object(auth,'MODE','account'):
            self.assertFalse(storage.local_ai_managed())
            self.assertEqual(storage.apply_local_ai_policy(p.copy()),p)
        with patch.dict(os.environ,{'BIS_AUTO_LOCAL_AI':'0'}):
            self.assertEqual(storage.apply_local_ai_policy(p.copy()),p)

    def test_workspace_effective_defaults_and_removed_manual_disable(self):
        with patch.dict(os.environ,{'BIS_AUTO_LOCAL_AI':'1'}):
            if auth.MODE=='account':
                self.skipTest('Managed settings are not enabled for shared account pilots')
            c=session()
            base=project(c,'Синтетическая проверка локального ИИ')
            data=c.get('/api/workspace').raise_for_status().json()
            self.assertTrue(data['localAIManaged'])
            self.assertTrue(data['localPlannerEnabled'])
            self.assertTrue(data['localExcerptEnabled'])
            self.assertIsInstance(data['voiceAvailable'],bool)
            self.assertIsInstance(data['ocrAvailable'],bool)
            for which in ['local-planner','local-excerpts']:
                r=c.post(base+'/'+which,json={'enabled':False,'version':data['project']['version']})
                self.assertEqual(r.status_code,409)
