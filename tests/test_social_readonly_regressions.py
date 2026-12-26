"""Offline dual-platform checks for honest coverage and parked local drafts."""
import json
import tempfile
import unittest
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from phoneflow import live, ownership, social_private_once as once, social_media_reply as media
from phoneflow.adapters import social_identity as native
from phoneflow.assistant import model, records
from phoneflow.console.access import Access
from test_social_multi_contact import MultiHandset
from test_social_scenario_stress import BIND


@contextmanager
def case(platform, *, enroll_second=True):
    with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
        root = Path(d)
        settings = {'_binding': BIND, '_lock_key': 'synthetic', 'device': {}}
        stack.enter_context(patch.object(ownership, 'authority_path', return_value=root/'authority.sqlite3'))
        stack.enter_context(patch.object(live, 'binding', return_value=(settings, 'fake', None)))
        records.preferences(root, 'save-profile', {'name': 'offline persona', 'revision': 0,
                                                   'style': 'short casual', 'use_by_default': True})
        cfg = model.Settings('local://harness', 'synthetic', provider='harness', allow_private=True)
        stack.enter_context(patch.object(model, 'load_settings', return_value=cfg))
        phone = MultiHandset(platform, 2)
        app = SimpleNamespace(work=root, access=Access({'lab': (root/'fake.toml', None)}))
        items = [once.save_contact(root, platform, 'lab', BIND,
                 native.ContactProof(platform, h.account, h.contact, h.name, ()), authorized=True, test=True)
                 for h in (phone.children if enroll_second else phone.children[:1])]
        if enroll_second:
            with once.db(root, True) as db:
                db.execute('UPDATE consent SET last_attempt=1 WHERE contact=?', (items[1].contact,))
        stack.enter_context(patch.object(once, 'session', side_effect=lambda *a, **kw: nullcontext((phone, BIND, Mock()))))
        stack.enter_context(patch.object(model, 'create_provider', return_value=phone))
        yield root, app, phone, items, cfg, settings


def prepare(root, h, item, cfg, settings):
    ai = once.reply_context.resolve(root, settings)
    context = {'epoch': item.epoch, 'policy': {'model': asdict(cfg), 'profile': ai['profile'], 'binding_ai': ai}}
    source = json.dumps(media.signature(h.rows), ensure_ascii=False, separators=(',', ':'))
    media.remember_unread(root, item.scope, 1, identity_verified=True)
    media.mark(root, item.scope, 'understood', source,
               json.dumps({'prepared_text': 'synthetic draft', 'prepared_context': context}, ensure_ascii=False))


class ReadOnlyCoverageTests(unittest.TestCase):
    def test_hidden_authorized_is_partial_without_fabricating_pending(self):
        for platform in ('douyin', 'xhs'):
            with self.subTest(platform=platform), case(platform) as (root, app, phone, items, *_):
                phone.children[0].unread = 0
                phone.hidden.add(phone.children[1].name)
                result = once.run(app, platform, 'lab', send=False)
                self.assertEqual((result['status'], result['coverage'], result['unseen_contacts']),
                                 ('partial', 'bounded_visible', 1))
                self.assertEqual((result['results'], result['remaining_unseen'], result['remaining_count']), ([], 0, 0))
                self.assertFalse(result['continuation'])
                self.assertIsNone(media.get_pending(root, items[1].scope))
                self.assertEqual((phone.children[1].unread, phone.sends), (1, 0))

    def test_hidden_known_pending_remains_known_not_invented(self):
        for platform in ('douyin', 'xhs'):
            with self.subTest(platform=platform), case(platform) as (root, app, phone, items, *_):
                phone.children[0].unread = 0
                phone.hidden.add(phone.children[1].name)
                media.remember_unread(root, items[1].scope, 1, identity_verified=True)
                before = media.get_pending(root, items[1].scope)
                result = once.run(app, platform, 'lab', send=False)
                self.assertEqual((result['status'], result['unseen_contacts'], result['remaining_unseen']), ('partial', 1, 1))
                self.assertEqual(result['results'], [{'name': items[1].name, 'status': 'not_visible'}])
                self.assertEqual(media.get_pending(root, items[1].scope), before)
                self.assertEqual(phone.sends, 0)

    def test_hidden_unauthorized_not_counted(self):
        for platform in ('douyin', 'xhs'):
            with self.subTest(platform=platform), case(platform, enroll_second=False) as (root, app, phone, items, *_):
                phone.children[0].unread = 0
                phone.hidden.add(phone.children[1].name)
                result = once.run(app, platform, 'lab', send=False)
                self.assertEqual((result['status'], result['coverage'], result['unseen_contacts']), ('no_unread','all_registered',0))
                self.assertEqual(result['results'], [])
                self.assertEqual((phone.children[1].unread, phone.sends), (1, 0))

    def test_visible_draft_does_not_upgrade_unseen_coverage(self):
        for platform in ('douyin', 'xhs'):
            with self.subTest(platform=platform), case(platform) as (root, app, phone, items, *_):
                phone.hidden.add(phone.children[1].name)
                result = once.run(app, platform, 'lab', send=False)
                self.assertEqual((result['status'], result['coverage'], result['unseen_contacts']), ('partial','bounded_visible',1))
                self.assertEqual([(r['name'], r['status']) for r in result['results']], [(items[0].name, 'drafted')])
                self.assertEqual((result['remaining_unseen'], phone.children[1].unread, phone.sends), (0, 1, 0))

    def test_local_only_prepared_resumes_inbox_for_next_contact(self):
        for platform in ('douyin', 'xhs'):
            with self.subTest(platform=platform), case(platform) as (root, app, phone, items, cfg, settings):
                prepare(root, phone.children[0], items[0], cfg, settings)
                result = once.run(app, platform, 'lab', send=False)
                self.assertEqual((result['status'], result['remaining_count']), ('completed', 0), result)
                self.assertEqual([(r['name'], r['status']) for r in result['results']],
                                 [(items[0].name, 'drafted'), (items[1].name, 'drafted')])
                self.assertEqual((phone.page, phone.children[1].unread, phone.sends), ('inbox', 0, 0))
                self.assertEqual(phone.children[0].draft, '')

    def test_actual_editor_draft_stops_batch_preserving_both(self):
        for platform in ('douyin', 'xhs'):
            with self.subTest(platform=platform), case(platform) as (root, app, phone, items, cfg, settings):
                prepare(root, phone.children[0], items[0], cfg, settings)
                phone.children[0].draft = 'synthetic draft'
                result = once.run(app, platform, 'lab', send=False)
                self.assertEqual((result['status'], result['remaining_count']), ('partial', 1), result)
                self.assertEqual([(r['name'], r['status']) for r in result['results']], [(items[0].name, 'needs_review')])
                self.assertTrue(result['results'][0].get('retained_editor'))
                self.assertEqual((phone.page, phone.children[0].draft, phone.children[1].unread, phone.sends),
                                 ('chat', 'synthetic draft', 1, 0))
                self.assertIsNone(media.get_pending(root, items[1].scope))


if __name__ == '__main__':
    unittest.main()
