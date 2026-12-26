from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from phoneflow import social_private_once as once, social_media_reply as media
from phoneflow.adapters.social_identity import ContactProof
from phoneflow.publishing import TargetUnavailable

BIND={"stable":True,"device_id":"device1","revision":"revision1"}

class RevocationTests(unittest.TestCase):
    def enroll(self,work,platform,binding=BIND):
        return once.save_contact(work,platform,"device",binding,ContactProof(platform,"account","contact","Test contact",()),authorized=True)
    def test_revocation_preserves_current_submission_or_receipt(self):
        for platform in ("douyin","xhs"):
            for status in ("submitting","submitted","unknown","confirmed","manual_handled","manual_closed"):
                with self.subTest(platform=platform,status=status),TemporaryDirectory() as t:
                    work=Path(t);item=self.enroll(work,platform)
                    media.remember_unread(work,item.scope,1,identity_verified=True)
                    media.mark(work,item.scope,status,"new-source","real-receipt")
                    self.assertEqual(once.revoke(work,platform,BIND,item.account,item.contact),1)
                    self.assertFalse(once.still_allowed(work,item))
                    # Simulate a stale callback carrying the old pending snapshot.
                    with self.assertRaises(ValueError):media.mark(work,item.scope,"revoked","old-source","old-evidence")
                    with self.assertRaises(TargetUnavailable):media.mark(work,item.scope,"needs_review","old-source","old-evidence")
                    row=media.get_pending(work,item.scope)
                    self.assertEqual((row["status"],row["source"],row["evidence"]),(status,"new-source","real-receipt"))
    def test_only_unfinished_scope_revoked_and_stale_worker_cannot_resurrect(self):
        with TemporaryDirectory() as t:
            work=Path(t);a=self.enroll(work,"douyin");b=self.enroll(work,"xhs")
            for item in (a,b):
                media.remember_unread(work,item.scope,1,identity_verified=True)
                media.mark(work,item.scope,"reading","source","evidence")
            self.assertEqual(once.revoke(work,"douyin",BIND,a.account,a.contact),1)
            self.assertEqual(media.get_pending(work,a.scope)["status"],"revoked")
            self.assertEqual(media.get_pending(work,b.scope)["status"],"reading")
            with self.assertRaises(TargetUnavailable):media.mark(work,a.scope,"understood","late","old draft")
            self.assertEqual(media.get_pending(work,a.scope)["evidence"],"evidence")
    def test_new_enrollment_between_revocation_and_cleanup_wins(self):
        for platform in ("douyin","xhs"):
            with self.subTest(platform=platform),TemporaryDirectory() as t:
                work=Path(t);a=self.enroll(work,platform)
                media.remember_unread(work,a.scope,1,identity_verified=True)
                original=once.db
                writes=0;replacement=[]
                @contextmanager
                def interleaved(path,write=False):
                    nonlocal writes
                    if write:
                        writes+=1
                        if writes==2:
                            # Explicit re-enrollment occurs after the old revoke
                            # committed, before its best-effort pending cleanup.
                            with patch.object(once,"db",original):replacement.append(self.enroll(work,platform))
                            media.remember_unread(work,a.scope,3,identity_verified=True)
                    with original(path,write) as conn:yield conn
                with patch.object(once,"db",interleaved):
                    self.assertEqual(once.revoke(work,platform,BIND,a.account,a.contact),1)
                self.assertFalse(once.still_allowed(work,a))
                self.assertTrue(once.still_allowed(work,replacement[0]))
                row=media.get_pending(work,a.scope)
                self.assertEqual((row["status"],row["unread"]),("pending",3))

    def test_cancelled_old_media_worker_leaves_new_enrollment_untouched(self):
        for platform in ("douyin","xhs"):
            with self.subTest(platform=platform),TemporaryDirectory() as t:
                work=Path(t);old=self.enroll(work,platform)
                media.remember_unread(work,old.scope,1,identity_verified=True)
                def changed(*args,**kwargs):
                    once.revoke(work,platform,BIND,old.account,old.contact)
                    replacement=self.enroll(work,platform)
                    media.remember_unread(work,replacement.scope,3,identity_verified=True)
                    raise RuntimeError("superseded fixture worker")
                with patch.object(once,"pending_source",return_value="old"),patch.object(media,"collect_turn",side_effect=changed):
                    with self.assertRaisesRegex(RuntimeError,"superseded"):once.collect_pending(work,old,None,[object()],None)
                row=media.get_pending(work,old.scope)
                self.assertEqual((row["status"],row["unread"]),("pending",3))
                self.assertFalse(once.still_allowed(work,old))

if __name__=="__main__":unittest.main()
