"""Offline-only social video evidence; no phone, media service or external API."""
import time
import unittest
from unittest.mock import Mock, patch
from xml.etree.ElementTree import Element, SubElement

from phoneflow import social_media_reply as media, video_media_evidence as video
from phoneflow.adapters.social_private_view import DOUYIN, XHS
from phoneflow.publishing import TargetUnavailable
from phoneflow.assistant import model
from test_social_media_reply import POST, OP, ED, TARGET, evidence


def selection():
    return media.Selected(TARGET, media.signature([OP,POST]), 1, 'video', POST['text'], POST['title'], POST['author'])


def clock_text(seconds):
    return '%d:%02d' % (seconds//60,seconds%60)


def player(package, *, position=4, duration=300, title=POST['title'], author=POST['author'], progress=True):
    root=Element('hierarchy')
    SubElement(root,'node',{'package':package,'class':'android.widget.TextView','text':title})
    SubElement(root,'node',{'package':package,'class':'android.widget.TextView','text':'@'+author})
    if progress:
        SubElement(root,'node',{'package':package,'class':'android.widget.SeekBar',
                                'content-desc':f'播放进度：{clock_text(position)} / {clock_text(duration)}'})
    return root


class OfflinePlayer:
    def __init__(self,platform,*,duration=300,clock=True,hide_after=None,loop_after=None):
        self.spec=media.SPECS[platform];self.duration=duration;self.clock=clock;self.pos=0
        self.opened=False;self.taps=[];self.pauses=[];self.captures=[];self.back=0
        self.control=Mock();self.control.remaining.return_value=150
        self.hide_after=hide_after;self.loop_after=loop_after
    def guard_call(self,**kwargs):pass
    def require_focus(self,package):assert package==self.spec.package
    def layout(self,**kw):
        if not self.opened:return Element('hierarchy')
        clock=self.clock and (self.hide_after is None or self.pos<self.hide_after)
        pos=1 if self.loop_after is not None and self.pos>=self.loop_after else self.pos
        return player(self.spec.package,position=pos,duration=self.duration,progress=clock)
    def tap(self,*point):
        assert not self.opened
        self.opened=True;self.taps.append(point)
    def pause(self,seconds):
        self.pauses.append(seconds)
        if self.opened:self.pos+=int(seconds)
    def capture(self,package):
        assert self.opened and package==self.spec.package
        self.captures.append(self.pos)
        return f'fake frame {self.pos}'.encode()
    def key(self,key):
        assert self.opened and key=='BACK'
        self.opened=False;self.back+=1


def visual_answer(selected, req):
    if req.get('verify_only'):
        return {'title':selected.title,'author':selected.author,'identity_verified':True}
    return evidence(selected,len(req['frames']))


class TimelineTests(unittest.TestCase):
    def test_native_clock_requires_exact_identity_and_explicit_unique_seekbar(self):
        for spec in (DOUYIN,XHS):
            root=player(spec.package, position=62,duration=612)
            self.assertEqual(video.native_position(root,spec.package,POST['title'],POST['author']),video.Position(62,612))
            self.assertIsNone(video.native_position(root,'other.package',POST['title'],POST['author']))
            self.assertIsNone(video.native_position(root,spec.package,'unrelated',POST['author']))
            progress=root[-1]
            progress.set('content-desc','01:02 / 10:12')  # a generic timestamp is not a playhead
            self.assertIsNone(video.native_position(root,spec.package,POST['title'],POST['author']))
            progress.set('content-desc','播放进度：11:70 / 10:12')
            self.assertIsNone(video.native_position(root,spec.package,POST['title'],POST['author']))
            progress.set('content-desc','Playback progress: 01:02 / 10:12')
            progress.set('visible-to-user','false')
            self.assertIsNone(video.native_position(root,spec.package,POST['title'],POST['author']))
            progress.set('visible-to-user','true')
            SubElement(root,'node',dict(progress.attrib))
            self.assertIsNone(video.native_position(root,spec.package,POST['title'],POST['author']))

    def test_planning_long_video_is_bounded_and_complete_never_inferred(self):
        delays=video.sampling_delays(video.Position(3,3600),3,3)
        self.assertGreater(len(delays),3);self.assertLessEqual(len(delays),8)
        self.assertLessEqual(sum(delays),video.MAX_PASSIVE_SECONDS)
        self.assertEqual(video.sampling_delays(None,3,3),(0,3,3))
        self.assertEqual(video.sampling_delays(video.Position(4,6),3,3),(0,1))
        times=video.distributed_targets(7200)
        self.assertEqual((len(times),times[0],times[-1]),(8,0,7199))
        result=video.timeline_evidence([video.Position(0,20),video.Position(19,20)],2)
        self.assertFalse(result['visual_complete']);self.assertEqual(result['sample_span_seconds'],19)
        result=video.timeline_evidence([video.Position(3,20),None,video.Position(6,20)],3)
        self.assertEqual(result['time_coverage'],'partial_timing');self.assertEqual(result['sample_positions_seconds'],[3,None,6])
        self.assertEqual(result['known_positions'],2);self.assertFalse(result['visual_complete'])
        self.assertEqual(video.timeline_evidence([video.Position(9,20),video.Position(2,20)],2)['time_coverage'],'unknown')

    @patch('phoneflow.social_media_reply.screen.read_screen',return_value=Mock(status='ready'))
    @patch('phoneflow.social_media_reply.observed_rows',return_value=([OP,POST],ED))
    def test_asynchronous_capture_timing_requires_bracket_and_can_recover_clock(self,rows,ready):
        sel=selection()
        for platform in ('douyin','xhs'):
            class MovingPlayer(OfflinePlayer):
                def capture(self,package):
                    frame=super().capture(package)
                    if len(self.captures)==2:self.pos+=2
                    return frame
            phone=MovingPlayer(platform);seen=[]
            def inspect(req):
                seen.append(req)
                return visual_answer(sel,req)
            result=media.collect(phone,platform,sel,inspect)
            self.assertIsNone(result['sample_positions_seconds'][1])
            self.assertEqual(result['time_coverage'],'partial_timing')
            self.assertEqual(seen[0]['frame_positions'],result['sample_positions_seconds'])
            self.assertFalse(result['visual_complete'])
            self.assertEqual(result['audio_coverage'],'unavailable')
            class RecoveredPlayer(OfflinePlayer):
                def layout(self,**kw):
                    self.clock=self.pos>=4
                    return super().layout(**kw)
            phone=RecoveredPlayer(platform);seen=[]
            result=media.collect(phone,platform,sel,inspect)
            self.assertEqual(result['frames_verified'],3)
            self.assertEqual(result['sample_positions_seconds'],[None,4,7])
            self.assertEqual(seen[0]['frame_positions'],[None,4,7])
            self.assertEqual(phone.back,1)
            class LoopDuringCapture(OfflinePlayer):
                def capture(self,package):
                    frame=super().capture(package)
                    if len(self.captures)==3:self.pos=0
                    return frame
            phone=LoopDuringCapture(platform);seen=[]
            result=media.collect(phone,platform,sel,inspect)
            self.assertEqual(result['frames_verified'],2)
            self.assertEqual(len(seen[0]['frames']),2)
            self.assertEqual(phone.back,1)
            class DurationChanged(OfflinePlayer):
                def capture(self,package):
                    frame=super().capture(package)
                    self.duration+=1
                    return frame
            phone=DurationChanged(platform);seen=[]
            with self.assertRaises(TargetUnavailable):
                media.collect(phone,platform,sel,inspect)
            self.assertEqual(seen,[])
            self.assertEqual(phone.back,0)

    @patch('phoneflow.social_media_reply.screen.read_screen',return_value=Mock(status='ready'))
    @patch('phoneflow.social_media_reply.observed_rows',return_value=([OP,POST],ED))
    def test_passive_capture_extends_only_for_verified_clock_and_handles_loop(self,rows,ready):
        sel=selection()
        for platform in ('douyin','xhs'):
            with self.subTest(platform=platform):
                phone=OfflinePlayer(platform,duration=300);seen=[]
                def understand(req):
                    seen.append(req)
                    return visual_answer(sel,req)
                result=media.collect(phone,platform,sel,understand)
                self.assertEqual(result['coverage'],'sampled');self.assertFalse(result['visual_complete'])
                self.assertEqual(result['time_coverage'],'timed_samples')
                self.assertEqual(result['duration_seconds'],300)
                self.assertGreater(result['frames_verified'],3);self.assertLessEqual(result['frames_verified'],8)
                self.assertEqual(seen[0]['frame_positions'],result['sample_positions_seconds'])
                self.assertEqual(phone.taps,[POST['point']]);self.assertEqual(phone.back,1)
                self.assertEqual(result['audio'],'unavailable');self.assertEqual(len(phone.captures),result['frames_verified']+1)
                self.assertLessEqual(sum(phone.pauses[1:-1]),video.MAX_PASSIVE_SECONDS)
                phone=OfflinePlayer(platform,clock=False);seek=Mock(side_effect=AssertionError('unknown clock must not seek'))
                result=media.collect(phone,platform,sel,lambda q:visual_answer(sel,q),read_frame_at=seek)
                self.assertEqual(result['frames_verified'],3);self.assertEqual(result['time_coverage'],'unknown');seek.assert_not_called()
                phone=OfflinePlayer(platform,hide_after=5)
                result=media.collect(phone,platform,sel,lambda q:visual_answer(sel,q))
                self.assertEqual(result['frames_verified'],3);self.assertEqual(result['duration_seconds'],300)
                self.assertEqual(result['time_coverage'],'partial_timing')
                phone=OfflinePlayer(platform,loop_after=10)
                result=media.collect(phone,platform,sel,lambda q:visual_answer(sel,q))
                self.assertGreaterEqual(result['frames_verified'],2);self.assertLess(result['frames_verified'],8)
                self.assertFalse(result['visual_complete'])

    @patch('phoneflow.social_media_reply.screen.read_screen',return_value=Mock(status='ready'))
    @patch('phoneflow.social_media_reply.observed_rows',return_value=([OP,POST],ED))
    def test_explicit_verified_seek_adapter_can_sample_long_video_across_duration(self,rows,ready):
        sel=selection()
        for platform in ('douyin','xhs'):
            phone=OfflinePlayer(platform,duration=1200);positions=[]
            def read_frame_at(ph,app,selected,target):
                positions.append(target);ph.pos=target
                return video.VerifiedVideoFrame(video.selection_key(app,selected),video.Position(target,ph.duration),ph.capture(ph.spec.package))
            result=media.collect(phone,platform,sel,lambda q:visual_answer(sel,q),read_frame_at=read_frame_at)
            self.assertEqual(positions,list(video.distributed_targets(1200)))
            self.assertEqual(result['sample_positions_seconds'],positions)
            self.assertEqual(result['frames_verified'],8);self.assertFalse(result['visual_complete']);self.assertEqual(phone.back,1)
            phone=OfflinePlayer(platform,duration=1200)
            def unrelated(ph,app,selected,target):
                return video.VerifiedVideoFrame(('another message',),video.Position(target,1200),b'frame')
            with self.assertRaises(TargetUnavailable):
                media.collect(phone,platform,sel,lambda q:visual_answer(sel,q),read_frame_at=unrelated)
            self.assertEqual(phone.back,0)


class AudioProofTests(unittest.TestCase):
    def test_vision_response_cannot_promote_its_own_transcript_or_full_coverage(self):
        sel=selection();src=evidence(sel)
        with self.assertRaises(TargetUnavailable):media.validate_evidence(sel,{**src,'audio':'verified','transcript':'invented speech'})
        with self.assertRaises(TargetUnavailable):media.validate_evidence(sel,{**src,'frames_verified':2},capture_count=3)
        result=media.validate_evidence(sel,{**src,'coverage':'complete','visual_complete':True,'duration_seconds':999})
        self.assertEqual(result['coverage'],'sampled');self.assertFalse(result['visual_complete'])
        self.assertEqual(result['audio'],'unavailable');self.assertNotIn('duration_seconds',result)

    def test_transcript_exact_message_provenance_segments_and_truncation(self):
        sel=selection();key=video.selection_key('douyin',sel)
        one=video.TranscriptSegment(0,6,'first segment');two=video.TranscriptSegment(6,20,'second segment')
        transcript=video.VerifiedTranscript(key,'native_transcript',20,(one,two))
        result=media.validate_evidence(sel,evidence(sel),platform='douyin',positions=(video.Position(0,20),video.Position(5,20),video.Position(10,20)),transcript=transcript)
        self.assertEqual(result['audio_coverage'],'complete_transcript');self.assertFalse(result['visual_complete'])
        self.assertIn('[6s-20s] second segment',result['transcript'])
        gap=video.VerifiedTranscript(key,'authorized_local_audio_transcript',20,(video.TranscriptSegment(9,20,'partial'),))
        self.assertEqual(video.transcript_evidence('douyin',sel,gap)['audio_coverage'],'partial_transcript')
        long=video.VerifiedTranscript(key,'native_transcript',20,(video.TranscriptSegment(0,20,'x'*3000),))
        self.assertEqual(video.transcript_evidence('douyin',sel,long)['audio_coverage'],'partial_transcript')
        for bad in (video.VerifiedTranscript(('different',),'native_transcript',20,(one,two)),
                    video.VerifiedTranscript(key,'model_guessed',20,(one,two)),
                    video.VerifiedTranscript(key,'native_transcript',10,(one,two)),
                    video.VerifiedTranscript(key,'native_transcript',20,(two,one)),
                    video.VerifiedTranscript(key,'native_transcript',20,(video.TranscriptSegment(0,20,'   '),))):
            with self.assertRaises(TargetUnavailable):video.transcript_evidence('douyin',sel,bad,duration=20)
        with self.assertRaises(TargetUnavailable):video.transcript_evidence('xhs',sel,transcript,duration=20)

    def test_cached_evidence_reused_only_for_same_order_and_current_version(self):
        sel=selection();key=video.selection_key('douyin',sel)
        text=media.Selected(TARGET,sel.snapshot,0,'text','old text')
        text_evidence={'title':'','author':'','kind':'text','observations':['old text'],'coverage':'visible_text'}
        transcript=video.VerifiedTranscript(key,'native_transcript',20,(video.TranscriptSegment(0,20,'native fixture'),))
        timed=(video.Position(0,20),video.Position(7,20),video.Position(19,20))
        current={'title':sel.title,'author':sel.author,**media.validate_evidence(sel,evidence(sel),platform='douyin',positions=timed,transcript=transcript)}
        def content(*items):return {**items[0],'all_selected_content':list(items)}
        self.assertTrue(media.cached_content_valid(content(text_evidence),[text]))
        self.assertTrue(media.cached_content_valid(content(current,text_evidence),[sel,text]))
        self.assertFalse(media.cached_content_valid(content(text_evidence,current),[sel,text]))
        self.assertFalse(media.cached_content_valid(content({**current,'title':'other title'}),[sel]))
        legacy={k:v for k,v in current.items() if k!='evidence_version'}
        self.assertFalse(media.cached_content_valid(content(legacy),[sel]))
        self.assertFalse(media.cached_content_valid(content({**current,'evidence_version':1}),[sel]))
        self.assertFalse(media.cached_content_valid(content({**current,'visual_complete':True}),[sel]))
        self.assertFalse(media.cached_content_valid(content({**current,'sample_positions_seconds':[19,5,1]}),[sel]))
        self.assertFalse(media.cached_content_valid(content({**current,'audio_source':None}),[sel]))
        self.assertFalse(media.cached_content_valid(content({**current,'audio_segments':[[1,20]]}),[sel]))
        self.assertFalse(media.cached_content_valid({**content(current),'audio':'unavailable'},[sel]))
        self.assertFalse(media.cached_content_valid(content({**current,'unrelated_private_data':'not evidence'}),[sel]))
        request=media.reply_request('douyin',sel,{**content(current),'prepared_context':{'private':'fixture'},'request_id':'fixture'}, {})
        self.assertEqual(request['items'][0]['selected_content'],current)
        self.assertNotIn('all_selected_content',request['items'][0]['selected_content'])

    @patch('phoneflow.social_media_reply.screen.read_screen',return_value=Mock(status='ready'))
    @patch('phoneflow.social_media_reply.observed_rows',return_value=([OP,POST],ED))
    def test_audio_reader_runs_only_after_exact_original_verified_and_rechecks_after(self,rows,ready):
        sel=selection();phone=OfflinePlayer('douyin',duration=300);order=[]
        def understand(req):
            order.append('verify' if req.get('verify_only') else 'visual')
            return visual_answer(sel,req)
        def transcript(ph,app,selected,timeline):
            order.append('transcript')
            return video.VerifiedTranscript(video.selection_key(app,selected),'native_transcript',300,(video.TranscriptSegment(0,300,'native fixture'),))
        result=media.collect(phone,'douyin',sel,understand,read_audio=transcript)
        self.assertEqual(order,['visual','verify','transcript','verify'])
        self.assertEqual(result['audio_source'],'native_transcript');self.assertFalse(result['visual_complete'])
        request=media.reply_request('douyin',sel,result,{})
        self.assertEqual(request['private_scope'],'social');self.assertIn('native fixture',request['items'][0]['selected_content']['transcript'])
        phone=OfflinePlayer('douyin',duration=300);read=Mock()
        def wrong(req):
            answer=visual_answer(sel,req)
            return {**answer,'author':'different'} if req.get('verify_only') else answer
        with self.assertRaises(TargetUnavailable):media.collect(phone,'douyin',sel,wrong,read_audio=read)
        read.assert_not_called()


class MediaModelOrderingTests(unittest.TestCase):
    def test_partial_timing_preserves_unknown_per_frame_in_model_batches(self):
        provider=Mock();seen=[]
        def answer(request,deadline):
            self.assertIn('null position',request['rule'])
            seen.extend(item['playback_position_seconds'] for item in request['items'])
            return {'items':[{'number':item['number'],'match':True,'visible_title':POST['title'],'visible_author':POST['author'],
                              'kind':'video','observation':'visible fixture'} for item in request['items']]}
        provider.complete.side_effect=answer
        vision=media.MediaModel(provider,time.monotonic()+30,encode=lambda _:b'jpeg')
        req={'title':POST['title'],'author':POST['author'],'frames':[b'fake']*5,'duration_seconds':300,'frame_positions':[None,21,None,100,100]}
        result=vision(req)
        self.assertEqual(seen,req['frame_positions'])
        self.assertEqual(result['observation_by_frame'],[0]*5)
        for bad in ([None]*5,[None,21,None,20,100],[None,True,None,100,100],[None,21,None,301,301]):
            with self.assertRaises(model.ModelInvalid):
                vision({**req,'frame_positions':bad})
        with self.assertRaises(model.ModelInvalid):
            vision({**req,'duration_seconds':video.MAX_DURATION_SECONDS+1})

    def test_long_sequence_batched_in_chronological_order_with_local_timing(self):
        provider=Mock();request_times=[]
        def answer(request,deadline):
            self.assertEqual(request['private_scope'],'social')
            self.assertLessEqual(len(request['items']),4)
            times=[item['playback_position_seconds'] for item in request['items']];request_times.extend(times)
            return {'items':[{'number':item['number'],'match':True,'visible_title':POST['title'],'visible_author':POST['author'],
                              'kind':'video','observation':f'scene {item["playback_position_seconds"]}'} for item in reversed(request['items'])]}
        provider.complete.side_effect=answer
        vision=media.MediaModel(provider,time.monotonic()+30,encode=lambda _:b'jpeg')
        targets=list(video.distributed_targets(300))
        result=vision({'title':POST['title'],'author':POST['author'],'frames':[b'fake']*8,'duration_seconds':300,'frame_positions':targets})
        self.assertEqual(request_times,targets);self.assertEqual(provider.complete.call_count,2)
        self.assertEqual(result['observations'],[f'scene {p}' for p in targets]);self.assertEqual(result['observation_by_frame'],list(range(8)))
        with self.assertRaises(model.ModelInvalid):vision({'title':POST['title'],'author':POST['author'],'frames':[b'fake']*9})


if __name__=='__main__':unittest.main()
