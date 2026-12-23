import tempfile,unittest
from pathlib import Path
from phoneflow import social_private_state as state
from phoneflow.assistant import records

class SocialPrivateStateTests(unittest.TestCase):
    def setUp(self):self.work=Path(self.enterContext(tempfile.TemporaryDirectory()));self.dy=('douyin','phone-A','account-A','ref-A');self.xhs=('xhs','phone-A','account-A','ref-A')
    def evidence(self,text='你好',ref='ref-A',**extra):
        return {'conversation_ref':ref,'identity_verified':True,'recipient':'同名联系人','messages':[{'actor':'operator','text':'你好呀'},{'actor':'customer','text':text}], 'unclassified_rows':0,**extra}
    def test_scope_and_identity_not_nickname(self):
        with self.assertRaises(LookupError):state.observe(self.work,*self.dy,verified_context=self.evidence())
        state.allow(self.work,*self.dy)
        with self.assertRaises(ValueError):state.observe(self.work,*self.dy,verified_context=self.evidence(identity_verified=False))
        state.allow(self.work,*self.xhs);a=state.observe(self.work,*self.dy,verified_context=self.evidence());b=state.observe(self.work,*self.xhs,verified_context=self.evidence('另一平台'))
        self.assertNotEqual(a['revision'],b['revision']);self.assertEqual(state.get(self.work,*self.dy)['messages'][-1]['text'],'你好')
        with self.assertRaises(LookupError):state.get(self.work,'douyin','phone-B','account-A','ref-A')
    def test_repeated_snapshot_stale_draft_and_manual_editor(self):
        state.allow(self.work,*self.dy);a=state.observe(self.work,*self.dy,verified_context=self.evidence());d=state.draft(self.work,*self.dy,revision=a['revision'],expected_draft='',text='在的')
        same=state.observe(self.work,*self.dy,verified_context=self.evidence());self.assertEqual(same['revision'],d['revision']);self.assertFalse(same['draft_stale'])
        new=state.observe(self.work,*self.dy,verified_context=self.evidence('第二条'));self.assertTrue(new['draft_stale']);self.assertEqual(new['draft'],'在的')
        with self.assertRaises(records.StaleRevision):state.draft(self.work,*self.dy,revision=a['revision'],expected_draft='在的',text='迟 arrival')
        busy=state.observe(self.work,*self.dy,verified_context=self.evidence('第二条',editor_busy=True))
        with self.assertRaises(records.StaleRevision):state.draft(self.work,*self.dy,revision=busy['revision'],expected_draft='在的',text='不能覆盖')
    def test_only_one_context_in_model_request(self):
        state.allow(self.work,*self.dy);state.allow(self.work,*self.xhs)
        a=state.observe(self.work,*self.dy,verified_context=self.evidence());state.observe(self.work,*self.xhs,verified_context=self.evidence('不应共享'))
        req=state.decision_request(a,{'persona':'自然回复'})
        self.assertTrue(req['private']);self.assertIn('抖音',req['goal']);self.assertNotIn('不应共享',str(req));self.assertNotIn('同名联系人',str(req));self.assertIn('你好',str(req))
        gap=state.observe(self.work,*self.dy,verified_context=self.evidence(unclassified_rows=1));self.assertEqual(gap['status'],'needs_review');self.assertIsNone(gap['current_turn_start'])

    def test_revoked_scope_needs_fresh_read_after_reallow(self):
        state.allow(self.work,*self.dy)
        a=state.observe(self.work,*self.dy,verified_context=self.evidence())
        state.draft(self.work,*self.dy,revision=a['revision'],expected_draft='',text='保留原稿')
        state.revoke(self.work,*self.dy)
        with self.assertRaises(LookupError):state.get(self.work,*self.dy)
        state.allow(self.work,*self.dy);pending=state.get(self.work,*self.dy)
        self.assertTrue(pending['refresh_required']);self.assertTrue(pending['draft_stale'])
        with self.assertRaises(ValueError):state.decision_request(pending,{'persona':'自然回复'})
        fresh=state.observe(self.work,*self.dy,verified_context=self.evidence())
        self.assertNotIn('refresh_required',fresh);self.assertEqual(fresh['draft'],'保留原稿')
