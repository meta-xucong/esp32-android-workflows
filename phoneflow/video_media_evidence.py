"""Identity-bound timing and transcript evidence for an opened social card.

No audio acquisition here: the only current social source is the screen.
Platform adapters may explicitly supply an authorized native transcript or a
transcription bound to a previously authorized local audio asset. No model
response can promote an observation into audio or complete visual coverage.
"""
from dataclasses import dataclass
import math
import re
from xml.etree.ElementTree import Element

from .device.views import label
from .publishing import TargetUnavailable

MAX_FRAMES = 8
MAX_PASSIVE_SECONDS = 32
MAX_DURATION_SECONDS = 6 * 3600
EVIDENCE_VERSION = 1
MEDIA_EVIDENCE_FIELDS = frozenset({'kind','observations','coverage','frames_verified','body_verified','evidence_version','audio','audio_coverage',
    'audio_source','transcript','audio_duration_seconds','audio_segments','audio_transcript_truncated',
    'time_coverage','visual_coverage','visual_complete','duration_seconds','sample_positions_seconds',
    'sample_span_seconds','known_positions','distinct_positions','observation_by_frame','frames_observed'})


@dataclass(frozen=True)
class Position:
    current: int
    duration: int


_TIME = r"(?:\d{1,2}:)?\d{1,3}:\d{2}"
_PROGRESS = re.compile(rf"(?:播放进度|Playback progress)\s*[:：]\s*({_TIME})\s*[/／]\s*({_TIME})", re.I)


def seconds(text):
    values = list(map(int, text.split(':')))
    if len(values) not in (2, 3) or values[-1] >= 60 or len(values) == 3 and values[-2] >= 60:
        return None
    result = sum(value * 60 ** place for place, value in enumerate(reversed(values)))
    return result if result <= MAX_DURATION_SECONDS else None


def valid_position(value):
    return (isinstance(value, Position) and type(value.current) is int and type(value.duration) is int
            and 0 <= value.current <= value.duration <= MAX_DURATION_SECONDS and value.duration > 0)


def native_position(tree, package, title, author):
    """Read the optional *explicit* native progress label only.

    Ambiguous layout, generic timestamps, unrelated countdowns, other package
    nodes or title/author not both visible are not timing evidence. No seek,
    tap, OCR of an arbitrary timer or guessing obfuscated platform controls.
    Actual availability on each application remains a real-device boundary.
    """
    if not isinstance(tree, Element) or not title or not author or title == author:
        return None
    nodes = [node for node in tree.iter('node') if node.get('package') == package and node.get('visible-to-user', 'true') != 'false']
    if any(node.get('class', '').endswith('EditText') for node in nodes):
        return None
    texts = [label(node).strip() for node in nodes if node.get('class', '').endswith('TextView')]
    if texts.count(title.strip()) != 1 or sum(t.lstrip('@').strip() == author.strip().lstrip('@').strip() for t in texts) != 1:
        return None
    progress = [node for node in nodes if node.get('class') == 'android.widget.SeekBar']
    if len(progress) != 1:
        return None
    match = _PROGRESS.fullmatch(progress[0].get('content-desc', '').strip())
    if match is None:
        return None
    current, duration = (seconds(value) for value in match.groups())
    value = Position(current, duration)
    return value if valid_position(value) else None


def sampling_delays(position, count, interval, *, available_seconds=None):
    """Default legacy sample if timing is unknown; bounded passive playback otherwise."""
    if not valid_position(position):
        return (0,) + (interval,) * (count - 1)
    # Never intentionally run past the visible duration into recommendations.
    # Capture and layout overhead may still advance/loop playback, so each
    # recognized clock is checked again by the collector.
    span = min(MAX_PASSIVE_SECONDS, max(0, position.duration - position.current - 1))
    if available_seconds is not None:
        span = min(span, max(0, int(available_seconds)))
    n = min(MAX_FRAMES, max(count, math.ceil(span / max(4, interval)) + 1), span + 1)
    if n < 2:
        return (0,)
    step = min(8, max(1, span // (n - 1)))
    return (0,) + (step,) * (n - 1)


def timeline_evidence(positions, frames):
    """Only local readings count; a sequence of discrete frames is never the whole video."""
    value = {'time_coverage': 'unknown', 'visual_coverage': 'sampled_frames', 'visual_complete': False}
    if len(positions) != frames or not positions:
        return value
    known = [p for p in positions if valid_position(p)]
    if not known:
        return value
    duration = known[0].duration
    offsets = [p.current for p in known]
    if any(p.duration != duration for p in known) or offsets != sorted(offsets):
        return value
    # A stalled/repeated timestamp proves neither progress nor additional
    # temporal coverage. All visual samples are still just screenshots.
    return {**value, 'time_coverage': 'timed_samples' if len(known)==frames else 'partial_timing', 'duration_seconds': duration,
            'sample_positions_seconds': [p.current if valid_position(p) else None for p in positions],
            'sample_span_seconds': offsets[-1]-offsets[0], 'known_positions': len(known),
            'distinct_positions': len(set(offsets))}


def selection_key(platform, selected):
    # In-memory exact binding, including message position and prior row
    # snapshot, not a title-only guessed identifier. Never send this to a model.
    return (platform, selected.recipient, selected.snapshot, selected.index, selected.title, selected.author)


def distributed_targets(duration, limit=MAX_FRAMES):
    """Bounded beginning-to-end sample plan for a positively verified seek reader."""
    if type(duration) is not int or not 2 <= duration <= MAX_DURATION_SECONDS or type(limit) is not int or not 2 <= limit <= MAX_FRAMES:
        raise TargetUnavailable
    count = min(duration, limit)
    return tuple((duration-1)*i//(count-1) for i in range(count))


@dataclass(frozen=True)
class VerifiedVideoFrame:
    selection: tuple
    position: Position
    screenshot: bytes


def positioned_frame(platform, selected, frame, target, duration):
    """Only the native adapter can assert it reached the exact original card and time."""
    if (not isinstance(frame, VerifiedVideoFrame) or frame.selection != selection_key(platform,selected)
            or not valid_position(frame.position) or frame.position.duration != duration
            or abs(frame.position.current-target)>1 or not isinstance(frame.screenshot,bytes) or not frame.screenshot):
        raise TargetUnavailable
    return frame.screenshot,frame.position


@dataclass(frozen=True)
class TranscriptSegment:
    start_seconds: int
    end_seconds: int
    text: str


@dataclass(frozen=True)
class VerifiedTranscript:
    selection: tuple
    source: str
    duration_seconds: int
    segments: tuple[TranscriptSegment, ...]


def transcript_evidence(platform, selected, transcript, *, duration=None):
    """Validate a transcript from a trusted, explicitly invoked local reader.

    A provider returning this object must have already positively identified
    the native transcript or authorized local audio asset *and* the original
    card. Do not implement a reader with blind playback or system/mic capture.
    """
    if transcript is None:
        return {'audio': 'unavailable', 'audio_coverage': 'unavailable'}
    if (not isinstance(transcript, VerifiedTranscript) or transcript.selection != selection_key(platform, selected)
            or transcript.source not in {'native_transcript', 'authorized_local_audio_transcript'}
            or type(transcript.duration_seconds) is not int or not 0 < transcript.duration_seconds <= MAX_DURATION_SECONDS
            or duration is not None and transcript.duration_seconds != duration
            or not isinstance(transcript.segments, tuple) or not 1 <= len(transcript.segments) <= 64):
        raise TargetUnavailable
    end = 0
    complete = True
    segments = []
    for segment in transcript.segments:
        if (not isinstance(segment, TranscriptSegment) or type(segment.start_seconds) is not int or
                type(segment.end_seconds) is not int or not end <= segment.start_seconds < segment.end_seconds <= transcript.duration_seconds or
                not isinstance(segment.text, str) or not segment.text.strip() or len(segment.text) > 3000):
            raise TargetUnavailable
        if segment.start_seconds != end:
            complete = False
        segments.append(segment)
        end = segment.end_seconds
    complete = complete and end == transcript.duration_seconds
    # Bound the model request, but never call a clipped transcript complete.
    lines = []
    included = []
    truncated = False
    size = 0
    for segment in segments:
        text = f'[{segment.start_seconds}s-{segment.end_seconds}s] {segment.text.strip()}'
        if size + len(text) + 1 > 3000:
            complete = False
            truncated = True
            if not lines:
                lines.append(text[:3000])
                included.append([segment.start_seconds,segment.end_seconds])
            break
        lines.append(text)
        included.append([segment.start_seconds,segment.end_seconds])
        size += len(text) + 1
    return {'audio': 'verified', 'audio_source': transcript.source,
            'audio_coverage': 'complete_transcript' if complete else 'partial_transcript',
            'transcript': '\n'.join(lines), 'audio_duration_seconds': transcript.duration_seconds,
            'audio_segments': included, 'audio_transcript_truncated': truncated}


def cached_media_valid(value):
    """Revalidate the current evidence version; legacy claims require recollection."""
    if (not isinstance(value,dict) or set(value)-MEDIA_EVIDENCE_FIELDS-{'title','author'} or type(value.get('evidence_version')) is not int
            or value['evidence_version']!=EVIDENCE_VERSION or value.get('kind') not in {'video','image_post'}):return False
    frames=value.get('frames_verified');observations=value.get('observations')
    if (type(frames) is not int or not 0<=frames<=MAX_FRAMES or not isinstance(observations,list) or not 1<=len(observations)<=12
            or any(not isinstance(text,str) or not text.strip() or len(text)>600 for text in observations)):
        return False
    references=value.get('observation_by_frame')
    if references is not None and (not isinstance(references,list) or len(references)!=frames or
            any(ref is not None and (type(ref) is not int or not 0<=ref<len(observations)) for ref in references) or
            type(value.get('frames_observed')) is not int or value.get('frames_observed')!=sum(ref is not None for ref in references)):
        return False
    if value['kind']=='video':
        if (frames<2 or value.get('coverage')!='sampled' or value.get('visual_coverage')!='sampled_frames'
                or value.get('visual_complete') is not False):return False
        times=value.get('sample_positions_seconds');duration=value.get('duration_seconds')
        if value.get('time_coverage')=='unknown':
            if any(value.get(k) is not None for k in ('sample_positions_seconds','duration_seconds','sample_span_seconds','known_positions','distinct_positions')):return False
        elif value.get('time_coverage') in {'timed_samples','partial_timing'}:
            if (type(duration) is not int or not 0<duration<=MAX_DURATION_SECONDS or not isinstance(times,list) or len(times)!=frames
                    or any(t is not None and (type(t) is not int or not 0<=t<=duration) for t in times)):return False
            recomputed=timeline_evidence([Position(t,duration) if t is not None else None for t in times],frames)
            if any(value.get(k)!=v for k,v in recomputed.items()):return False
        else:return False
    else:
        if (value.get('coverage')!='visible_post' or not (value.get('body_verified') is True or frames>=1) or
                any(value.get(k) is not None for k in ('time_coverage','visual_complete','duration_seconds','sample_positions_seconds'))):return False
    if value.get('audio')=='unavailable':
        return value.get('audio_coverage')=='unavailable' and all(value.get(k) is None for k in (
            'audio_source','transcript','audio_duration_seconds','audio_segments','audio_transcript_truncated'))
    if (value['kind']!='video' or value.get('audio')!='verified' or value.get('audio_source') not in
            {'native_transcript','authorized_local_audio_transcript'} or value.get('audio_coverage') not in
            {'complete_transcript','partial_transcript'} or not isinstance(value.get('transcript'),str) or
            not value['transcript'].strip() or len(value['transcript'])>3000):return False
    duration=value.get('audio_duration_seconds');video_duration=value.get('duration_seconds')
    segments=value.get('audio_segments');truncated=value.get('audio_transcript_truncated')
    if (type(duration) is not int or not 0<duration<=MAX_DURATION_SECONDS or video_duration is not None and duration!=video_duration
            or not isinstance(segments,list) or not 1<=len(segments)<=64 or type(truncated) is not bool):return False
    previous=0;complete=not truncated
    for segment in segments:
        if (not isinstance(segment,list) or len(segment)!=2 or any(type(t) is not int for t in segment)
                or not previous<=segment[0]<segment[1]<=duration):return False
        if segment[0]!=previous:complete=False
        previous=segment[1]
    complete=complete and previous==duration
    return value['audio_coverage']==('complete_transcript' if complete else 'partial_transcript')
