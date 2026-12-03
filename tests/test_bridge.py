"""Runs native_bridge.lua against a fake Resolve (needs lupa). No real project is touched."""
import base64
import json
import tempfile
import time
import unittest
from pathlib import Path

import lupa

from worker import write_state

ROOT = Path(__file__).resolve().parent.parent

FAKE = r'''
local function item(s, e, path) return {
    GetName=function() return 'clip' end, GetStart=function() return s end, GetEnd=function() return e end,
    GetMediaPoolItem=function() return {GetClipProperty=function() return {['File Path']=path, FPS='24'} end} end,
    GetSourceStartTime=function() return 0 end, GetSourceEndTime=function() return (e-s)/24 end,
    GetSourceStartFrame=function() return 0 end, GetSourceEndFrame=function() return e-s end,
    GetClipEnabled=function() return true end,
    GetSourceAudioChannelMapping=function() return '{"track_mapping":{"1":{"channel_idx":[1,2],"mute":false}}}' end}
end
tracks = {video={{item(86400, 90721, 'C:/v.mp4')}, {item(86400, 87000, 'C:/cam.mp4')}},
          audio={{item(86400, 90721, 'C:/v.mp4')}, {item(86400, 90721, 'C:/music.wav')}}}
timeline = {GetName=function() return 'Edit' end, GetUniqueId=function() return 'tl1' end,
    GetSettings=function() return {timelineFrameRate='24', timelineResolutionWidth='1920', timelineResolutionHeight='1080'} end,
    GetSetting=function() return '24' end, GetStartFrame=function() return 86400 end, GetEndFrame=function() return 90721 end,
    GetTrackCount=function(self, kind) return #tracks[kind] end,
    GetItemListInTrack=function(self, kind, i) return tracks[kind][i] end,
    GetTrackName=function(self, kind, i) return kind .. ' ' .. i end, GetIsTrackEnabled=function() return true end,
    GetTrackSubType=function() return 'stereo' end}
rendering, jobs, settings_log = false, {}, {}
status_calls = 0
project = {GetName=function() return 'P' end,
    IsRenderingInProgress=function() if slow_jobs then return false end; local r = rendering; rendering = false; return r end,
    GetCurrentTimeline=function() return timeline end, SetCurrentTimeline=function() return true end,
    GetRenderJobList=function() return {{OutputFilename='Other 7.mp4'}} end,
    LoadRenderPreset=function() return true end, SetCurrentRenderMode=function() return true end,
    GetCurrentRenderFormatAndCodec=function() return {format='mp4', codec='H264'} end,
    SetRenderSettings=function(self, s) table.insert(settings_log, s); return true end,
    AddRenderJob=function() table.insert(jobs, 'job' .. #jobs + 1); return jobs[#jobs] end,
    DeleteRenderJob=function() return true end,
    StartRendering=function(self, ids) started = ids; rendering = true; return true end,
    StopRendering=function() stopped = (stopped or 0) + 1; return true end,
    GetRenderJobStatus=function(self, id)
        local n = tonumber(id:sub(4))
        if stuck_jobs then
            -- the second job hangs at 40% (the first finished) until it is queued again
            if n == 1 then return {JobStatus='Complete', CompletionPercentage=100} end
            if n == 2 then return {JobStatus='Rendering', CompletionPercentage=40} end
            if n == 3 then return {JobStatus='Ready', CompletionPercentage=0} end
            return {JobStatus='Complete', CompletionPercentage=100}
        end
        if not slow_jobs then return {JobStatus='Complete', CompletionPercentage=100} end
        status_calls = status_calls + 1
        return {JobStatus=status_calls > n * 6 and 'Complete' or 'Rendering', CompletionPercentage=50}
    end}
resolve = {GetProjectManager=function() return {GetCurrentProject=function() return project end,
    SaveProject=function() return true end} end}
appended, colors, linked, markers, video_tracks = {}, {}, {}, {}, 1
timelines = {{GetName=function() return 'Edit (cuts)' end, GetStartFrame=function() return 100 end,
    GetEndFrame=function() return 500 end, GetSettings=function() return {timelineResolutionWidth='1280', timelineResolutionHeight='720'} end}}
cut_items = {video={}, audio={}}
cuts = {GetName=function() return created end, GetStartFrame=function() return 86400 end, GetEndFrame=function() return 90721 end,
    SetSettings=function() return true end, GetSettings=function() return {timelineResolutionWidth='1920', timelineResolutionHeight='1080'} end,
    GetTrackCount=function(self, kind) return kind == 'video' and video_tracks or 1 end,
    GetItemListInTrack=function(self, kind, i) return (cut_items[kind][i] or {}) end,
    AddTrack=function(self, kind) if kind == 'video' then video_tracks = video_tracks + 1 end; return true end,
    GetTrackSubType=function() return 'stereo' end,
    SetClipsLinked=function(self, items, on) table.insert(linked, #items); return true end,
    DeleteClips=function(self, items) removed = (removed or 0) + #items; return true end,
    AddMarker=function(self, frame, color, name) table.insert(markers, frame); return true end}
pool = {CreateEmptyTimeline=function(self, name) created = name; table.insert(timelines, cuts); return cuts end,
    AppendToTimeline=function(self, infos)
        local info = infos[1]
        table.insert(appended, info)
        local m = info.mediaPoolItem
        local length = (m.one_frame and 1) or math.floor((info.endFrame - info.startFrame) / (m.scale or 1) + 0.5) + (m.extra or 0)
        local s, e = info.recordFrame, info.recordFrame + length
        local piece = {GetStart=function() return s end, GetEnd=function() return e end, GetClipEnabled=function() return true end,
            SetClipColor=function(_, c) table.insert(colors, c) end, SetSourceAudioChannelMapping=function() return true end}
        local kind = info.mediaType == 1 and 'video' or 'audio'
        cut_items[kind][info.trackIndex] = cut_items[kind][info.trackIndex] or {}
        table.insert(cut_items[kind][info.trackIndex], piece)
        return {piece} end,
    DeleteTimelines=function() deleted = true; return true end}
bins, imported = {}, {}
function media_at(path) return {GetClipProperty=function() return {['File Path']=path, FPS='24'} end} end
pool.GetRootFolder = function() return {GetSubFolderList=function() return bins end} end
pool.AddSubFolder = function(self, root, name)
    local bin = {GetName=function() return name end, GetClipList=function() return imported end}
    table.insert(bins, bin); return bin end
pool.GetCurrentFolder = function() return 'previous' end
pool.SetCurrentFolder = function() return true end
pool.ImportMedia = function(self, paths) local m = media_at(paths[1]); m.still = true; table.insert(imported, m); return {m} end
function reel_maker(self, name, clips)
    reel_made = {}
    for _, clip in ipairs(clips) do table.insert(reel_made, clip:GetClipProperty()['File Path']) end
    table.insert(timelines, {GetName=function() return name end})
    return true
end
project.GetMediaPool = function() return pool end
project.GetTimelineCount = function() return #timelines end
project.GetTimelineByIndex = function(self, i) return timelines[i] end
project.SetCurrentTimeline = function(self, t) current_timeline = t; return true end
prefs = {}
fusion = {SetPrefs=function(self, k, v) prefs[k] = v end, GetPrefs=function(self, k) return prefs[k] end,
    SavePrefs=function() end}
'''


class BridgeTest(unittest.TestCase):
    def run_bridge(self, respond):
        home = Path(tempfile.mkdtemp())
        (home / 'heartbeat.lua').write_text(f'return {{time={int(time.time())}}}', encoding='utf-8')
        lua = lupa.LuaRuntime(unpack_returned_tuples=True)
        lua.execute(FAKE)
        g = lua.globals()
        def wait(seconds):
            request = json.loads(base64.b64decode(g.prefs['Global.AudioSectionsRequestV2']))
            respond(home, request, g)
        g.bmd = lua.table(wait=wait)
        script = (ROOT / 'native_bridge.lua').read_text(encoding='utf-8')
        lua.execute(script.replace('__HOME__', '"' + home.as_posix() + '"'))
        result = g.prefs['Global.AudioSectionsResultV1']
        return g, result and json.loads(base64.b64decode(result))

    def test_describes_every_track_and_renders_marked_ranges(self):
        seen = {}
        def respond(home, request, g):
            seen.update(request)
            write_state(home, request['id'], 'ready', preset='Audio Sections High', output='C:/out',
                        jobs=[dict(name='v 1', mark_in=87000, mark_out=88199), dict(name='v 2', mark_in=89000, mark_out=90720)])
        g, result = self.run_bridge(respond)
        timeline = seen['timeline']
        self.assertEqual([len(timeline['audio']), len(timeline['video'])], [2, 2])
        self.assertEqual(timeline['audio'][1]['items'][0]['path'], 'C:/music.wav')
        self.assertIn('channel_idx', timeline['audio'][0]['items'][0]['mapping'])
        self.assertEqual(seen['queued'], ['Other 7'])
        self.assertEqual(result['status'], 'complete', result)
        log = [dict(s) for s in g.settings_log.values()]
        self.assertEqual([(s['MarkIn'], s['MarkOut'], s['CustomName'], s['SelectAllFrames']) for s in log],
                         [(87000, 88199, 'v 1', False), (89000, 90720, 'v 2', False)])
        self.assertEqual(list(g.started.values()), ['job1', 'job2'])

    def test_waits_for_every_job_when_resolve_pauses_between_jobs(self):
        def respond(home, request, g):
            if not g.slow_jobs:
                g.slow_jobs = True
                write_state(home, request['id'], 'ready', preset='p', output='C:/out',
                            jobs=[dict(name=f'v {n}', mark_in=86400 + n, mark_out=86401 + n) for n in range(3)])
        g, result = self.run_bridge(respond)
        self.assertEqual(result['status'], 'complete', result)
        self.assertGreater(g.status_calls, 3 * 6)

    def test_stalled_render_is_restarted_from_the_first_unfinished_clip(self):
        def respond(home, request, g):
            if not g.stuck_jobs:
                g.stuck_jobs = True
                write_state(home, request['id'], 'ready', preset='p', output='C:/out',
                            jobs=[dict(name=f'v {n}', mark_in=86400 + n, mark_out=86401 + n) for n in range(3)])
        g, result = self.run_bridge(respond)
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual(g.stopped, 1)
        self.assertEqual(list(g.jobs.values()), ['job1', 'job2', 'job3', 'job4', 'job5'])    # v 1 and v 2 queued again
        self.assertEqual([s['CustomName'] for s in g.settings_log.values()][3:], ['v 1', 'v 2'])

    def test_queued_timeline_renders_from_its_own_timeline_into_its_own_folder(self):
        def respond(home, request, g):
            write_state(home, request['id'], 'ready', preset='p', output='C:/out', jobs=[
                dict(id='0', name='a 1', mark_in=100, mark_out=200, timeline='Edit (cuts)', t_start=100, t_end=500, output='C:/other'),
                dict(id='1', name='b 1', mark_in=87000, mark_out=88199, output='C:/out')])
        g, result = self.run_bridge(respond)
        self.assertEqual(result['status'], 'complete', result)
        log = [dict(s) for s in g.settings_log.values()]
        self.assertEqual([(s['CustomName'], s['TargetDir'], s['FormatWidth']) for s in log],
                         [('a 1', 'C:/other', 1280), ('b 1', 'C:/out', 1920)])
        self.assertEqual(g.current_timeline.GetName(g.current_timeline), 'Edit')        # back on the open timeline

    def test_queued_timeline_that_changed_is_refused(self):
        def respond(home, request, g):
            write_state(home, request['id'], 'ready', preset='p', output='C:/out', jobs=[
                dict(id='0', name='a 1', mark_in=100, mark_out=200, timeline='Edit (cuts)', t_start=100, t_end=999, output='C:/other')])
        g, result = self.run_bridge(respond)
        self.assertEqual(result['status'], 'error')
        self.assertIn('changed after it was queued', result['message'])
        self.assertEqual(len(g.jobs), 0)

    def test_reel_becomes_a_new_timeline_in_the_order_given(self):
        results = []
        def respond(home, request, g):
            g.pool.CreateTimelineFromClips = g.reel_maker
            result = g.prefs['Global.AudioSectionsResultV1']
            result = result and json.loads(base64.b64decode(result))
            if not results:
                results.append(None)
                write_state(home, request['id'], 'ready', seq=1, action='reel', name='Edit (cuts)',
                            files=['C:/reel/01 a 3T.mp4', 'C:/reel/02 a 1T.mp4'])
            elif result and result.get('status') == 'reel_ready':
                results.append(result)
                write_state(home, request['id'], 'cancelled')
        g, _ = self.run_bridge(respond)
        self.assertEqual(results[-1]['timeline'], 'Edit (cuts) 2')            # the name was taken, so it is numbered
        self.assertEqual(list(g.reel_made.values()), ['C:/reel/01 a 3T.mp4', 'C:/reel/02 a 1T.mp4'])
        self.assertEqual(len(g.jobs), 0)

    def test_cancel_in_editor_queues_nothing(self):
        g, _ = self.run_bridge(lambda home, request, g: write_state(home, request['id'], 'cancelled'))
        self.assertEqual(len(g.jobs), 0)
        self.assertEqual(g.prefs['Global.AudioSectionsActiveV1'], '')

    def test_timeline_edited_while_choosing_is_rejected(self):
        def respond(home, request, g):
            write_state(home, request['id'], 'ready', preset='p', output='C:/out', jobs=[dict(name='a', mark_in=1, mark_out=2)])
            g.timeline.GetEndFrame = lambda self: 99999
        g, result = self.run_bridge(respond)
        self.assertEqual(result['status'], 'error')
        self.assertIn('edited', result['message'])
        self.assertEqual(len(g.jobs), 0)

    def test_cuts_then_pieces_then_render_from_cuts(self):
        results = []
        def respond(home, request, g):
            last = g.prefs['Global.AudioSectionsResultV1']
            last = last and json.loads(base64.b64decode(last))
            if last and last.get('seq') and (not results or results[-1] != last):
                results.append(last)
            if not results:
                write_state(home, request['id'], 'ready', seq=1, action='cuts', teaser=720,
                            clips=[dict(first=600, last=1199), dict(first=2000, last=2999)])
            elif len(results) == 1:
                write_state(home, request['id'], 'ready', seq=2, action='pieces', timeline=results[0]['timeline'])
            else:
                pieces = results[1]['pieces']
                write_state(home, request['id'], 'ready', seq=3, action='render', timeline=results[0]['timeline'],
                            preset='p', output='C:/out',
                            jobs=[dict(name=f'v {n}', mark_in=x['start'], mark_out=x['end'] - 1) for n, x in enumerate(pieces, 1)])
        g, result = self.run_bridge(respond)
        self.assertEqual((results[0]['status'], results[0]['timeline'], results[0]['start']), ('cuts_ready', 'Edit (cuts 2)', 86400))
        placed = [dict(a) for a in g.appended.values()]
        # Clip 1 = source frames 600-1199: V1, A1, A2 (V2's camera item ends before it). endFrame is exclusive.
        self.assertEqual([(a['mediaType'], a['trackIndex'], a['startFrame'], a['endFrame'], a['recordFrame']) for a in placed],
                         [(1, 1, 600, 1200, 87000), (2, 1, 600, 1200, 87000), (2, 2, 600, 1200, 87000),
                          (1, 1, 2000, 3000, 88400), (2, 1, 2000, 3000, 88400), (2, 2, 2000, 3000, 88400)])
        self.assertEqual(list(g.colors.values()), ['Teal'] * 3 + ['Orange'] * 3)
        self.assertEqual(list(g.linked.values()), [3, 3])          # each clip's video + audio linked
        # Teaser-end marker 720 frames into the 1000-frame clip only (the 600-frame clip is shorter than a teaser).
        self.assertEqual(list(g.markers.values()), [2720])
        self.assertEqual(g.video_tracks, 2)
        self.assertEqual([dict(x) if not isinstance(x, dict) else x for x in results[1]['pieces']],
                         [{'start': 87000, 'end': 87600}, {'start': 88400, 'end': 89400}])
        self.assertEqual(result['status'], 'complete', result)
        log = [dict(x) for x in g.settings_log.values()]
        self.assertEqual([(x['MarkIn'], x['MarkOut']) for x in log], [(87000, 87599), (88400, 89399)])
        self.assertEqual(g.current_timeline.GetName(g.current_timeline), 'Edit (cuts 2)')   # rendered from the cuts

    def test_render_from_cuts_refused_after_unloaded_edits(self):
        def respond(home, request, g):
            write_state(home, request['id'], 'ready', seq=1, action='render', timeline='Edit (cuts)',
                        preset='p', output='C:/out', jobs=[dict(name='a', mark_in=1, mark_out=2)])
        g, result = self.run_bridge(respond)
        self.assertEqual(result['status'], 'error')
        self.assertIn('Load edits', result['message'])

    def test_still_on_video_track_uses_its_video_and_undo_deletes_cuts(self):
        sent = []
        def respond(home, request, g):
            last = g.prefs['Global.AudioSectionsResultV1']
            last = last and json.loads(base64.b64decode(last))
            if last and last.get('seq') and (not sent or sent[-1] != last):
                sent.append(last)
            if not sent:
                # V1 is one giant still image; its helper-made video is passed for that item.
                g.tracks.video[1][1].GetMediaPoolItem = lambda self: g.media_at('C:/giant.png')
                write_state(home, request['id'], 'ready', seq=1, action='cuts', teaser=720,
                            clips=[dict(first=600, last=1199), dict(first=2000, last=2999)],
                            stills={'video1:86400': 'C:/stills/giant 1.mp4'})
            elif len(sent) == 1:
                write_state(home, request['id'], 'ready', seq=2, action='undo', timeline=sent[0]['timeline'])
            else:
                write_state(home, request['id'], 'cancelled')
        g, result = self.run_bridge(respond)
        self.assertEqual([x['status'] for x in sent], ['cuts_ready', 'undone'], sent)
        placed = [dict(a) for a in g.appended.values()]
        video = [a for a in placed if a['mediaType'] == 1]
        # Each V1 piece comes from the still's video, frames counted from the item start; imported once.
        self.assertEqual([(a['mediaPoolItem'].still, a['startFrame'], a['endFrame']) for a in video],
                         [(True, 600, 1200), (True, 2000, 3000)])
        self.assertEqual(len(g.imported), 1)
        self.assertEqual(g.bins[1].GetName(g.bins[1]), 'Audio Sections stills')
        self.assertTrue(g.deleted)                                     # the cuts timeline is gone
        self.assertEqual(g.current_timeline.GetName(g.current_timeline), 'Edit')   # back on the original

    def cuts_only(self, setup):
        def respond(home, request, g):
            last = g.prefs['Global.AudioSectionsResultV1']
            if last and json.loads(base64.b64decode(last)).get('seq'):
                return write_state(home, request['id'], 'cancelled')
            setup(g)
            write_state(home, request['id'], 'ready', seq=1, action='cuts', teaser=720,
                        clips=[dict(first=600, last=1199), dict(first=2000, last=2999)])
        return self.run_bridge(respond)

    def test_media_at_another_frame_rate_is_measured_and_replaced(self):
        def setup(g):
            quarter = g.media_at('C:/music 15fps.wav')
            quarter.scale = 0.25                       # 1 timeline frame = 0.25 of this media's frames
            g.tracks.audio[2][1].GetMediaPoolItem = lambda self: quarter
        g, result = self.cuts_only(setup)
        self.assertEqual(result['status'], 'cuts_ready', result)
        music = [dict(a) for a in g.appended.values() if dict(a)['mediaPoolItem'].scale]
        # First piece: placed at 600 source frames, came out 2400 long, removed, placed again at 150 from 150.
        # Second piece reuses the measured rate straight away: offset 2000 -> 500, length 1000 -> 250.
        self.assertEqual([(a['startFrame'], a['endFrame']) for a in music], [(600, 1200), (150, 300), (500, 750)])
        self.assertEqual(g.removed, 1)

    def test_piece_stuck_at_one_frame_stops_and_removes_the_cuts_timeline(self):
        def setup(g):
            still = g.media_at('C:/odd.jfif')
            still.one_frame = True
            g.tracks.video[1][1].GetMediaPoolItem = lambda self: still
        g, result = self.cuts_only(setup)
        self.assertEqual(result['status'], 'command_error', result)
        self.assertIn('came out 1 frames long instead of 600', result['message'])
        self.assertTrue(g.deleted)

    def test_audio_two_frames_long_is_accepted_as_is(self):
        def setup(g):
            loose = g.media_at('C:/music.wav')
            loose.extra = 2                            # Resolve lands audio 2 frames long, like 3769 for 3767
            g.tracks.audio[2][1].GetMediaPoolItem = lambda self: loose
        g, result = self.cuts_only(setup)
        self.assertEqual(result['status'], 'cuts_ready', result)
        self.assertIsNone(g.removed)                   # nothing re-placed for a rounding difference


if __name__ == '__main__':
    unittest.main()
