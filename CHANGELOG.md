# Changelog

## 1.46

- Subtitles: the outline and the text always line up. Sounds like [GASPS] no longer share the screen with words, which
  is what pushed them apart.
- Subtitles: a sound is written once, not "moans moans", and not again within 3 seconds.

## 1.45

- Loading bars wherever Audio Sections is working: scanning audio, looking for still clips before the thumbnail
  editor opens, drawing thumbnails and getting screencaps, waiting for Resolve, downloads and making a teaser reel.
- While rendering, a second bar keeps moving and says what is being done to which clip.
- Review thumbnails: Random background for selected gives the selected thumbnails another picture.

## 1.44

- The waveform now sits under the audio tracks list, so it stays in view on 1080p screens too.

## 1.43

- Sound at the start of videos, teasers or both: tick which ones and choose a sound file. It plays over the opening
  along with the clip's own sound, so nothing gets longer.
- The window opens as tall as the screen allows, so the waveform is no longer squeezed out of view on larger screens.

## 1.42

- Review thumbnails: drag the inner edge of the red box to give the visualizer more or less room (4% to 60% of the
  screen); the thumbnail's text moves out of its way.
- Review thumbnails: with Add subtitles on, a yellow box shows where subtitles will go, with a sample line at its real
  size. Drag it to place the subtitles anywhere, drag its sides to set how wide a line may get, double-click it to put
  it back at the bottom.

## 1.41

- Visualizer: a Slim waveform style (now the default) like the reference: a hairline along the edge and fine needles,
  narrow at the root and tapering to a point. They stand where the sound's pitches are and are as tall as the sound
  is loud, rising quickly and easing away smoothly.

## 1.40

- Ticking Add subtitles, or clicking Render with it ticked, now offers the subtitle engine download right there when it
  is not installed yet, instead of an error pointing to Check for updates.
- Visualizer: a new Waveform ribbon style (now the default): the loudness of the last few seconds as a smooth shape
  growing from the edge, like the reference video. Every style is now drawn at full resolution with smooth edges.

## 1.39

- With the audio visualizer on, the thumbnail's text is moved up so it stays above the visualizer strip instead of
  being covered by it.
- Visualizer style (the Style… button beside Audio visualizer): six looks (neon bars, mirrored bars, thin bars,
  LED equalizer, wave line, filled spectrum); any edge of the screen; black or transparent background; size; your
  own list of colours, shown from the base to the peaks, as a rotating gradient, or as one cycling colour; glow;
  and a live preview.
- With the visualizer on, the thumbnail editor outlines its area in red and keeps text out of it (turn the outline
  off in the style window).

## 1.38

- "Burn in subtitles" is now called "Add subtitles".
- Fix the sound tagger download showing more than 100% (its expected size was wrong; the file was always checked).

## 1.37

- Subtitles also show human sounds that are not words, such as [LAUGHS], [MOANS], [GROANS], [SIGHS], [GASPS] and
  [PANTING], in light blue between the spoken words. Check for updates offers the sound tagger it needs (75 MB)
  along with the speech download; subtitles work without it, just without these tags.
- Subtitle look from Text+: under Burn in subtitles, pick a Text+ saved as a .setting file (or a Text+ node copied
  in Fusion and pasted into a text file) and the subtitles take its font, fill colour, outline and shadow. Left
  empty, they keep the thumbnail's look.
- Subtitle colours: swatches under Burn in subtitles set the text, the word being spoken, the outline, the shadow
  and the sound tags. Spoken starts as the thumbnail title's colour.

## 1.36

- Audio visualizer: a strip of glowing bars along the bottom of the video that follows the sound, its colour
  cycling pink, purple and light blue on black. Under Output choose Off, On clips shown as their thumbnail, or
  On every clip; teasers get it too.
- Subtitles: Burn in subtitles under Output recognises the speech of each clip and burns it in a few words at a
  time in the thumbnail's font, the word being spoken in the title colour; fillers ("um") and cut-off words are
  kept. Recognition runs on the graphics card (NVIDIA, AMD or Intel). Check for updates offers the one-time
  download it needs: the speech program (44 MB) and the speech model (3.1 GB).

## 1.35

- Teaser reel: Open as timeline in Resolve puts the chosen teasers, in your order and with their fades, on a new
  timeline to review before exporting. Its clips are kept in a "… timeline parts" folder beside the teasers and in
  an "Audio Sections reels" bin. Make reel still makes the finished video directly.
- Teaser reel: Shuffle puts the reel's teasers in a random order.
- Teaser reel: Teasers from chooses which of the project's timelines to pick from (each with the name and
  folder it was rendered to), or Other folder… for any folder. A reel can mix teasers from several.

## 1.34

- Teaser reel: the Teaser reel… button under Output lists the finished teasers of the output folder. Add them by
  double-click or by number (3, 7, 12-15), put them in order with Move up / Move down, play any of them in the
  computer's media player to check it, and Make reel joins them into one video where each fades out and the next
  fades in.

## 1.33

- Whole-timeline clip: a checkbox "and show its thumbnail as its whole video" under Also render the whole timeline
  as one clip. The still-video check ticks it when the whole timeline is a still card; tick or untick it yourself
  and your choice is kept.

## 1.32

- The whole-timeline clip is checked for still video too: when the entire timeline is only a still card, the
  full clip (and its teaser) shows the thumbnail from start to end, and the summary and final window say so.

## 1.31

- Queue several timelines of one project: set a timeline up as usual and click Add to queue instead of Render,
  then open the next timeline and run Audio Sections again. Render on the last one renders every queued
  timeline first, each from its own timeline into its own folder with its own names, titles, thumbnails and
  TEASER numbers. The window lists what is waiting; Clear queue empties it. A queued timeline that was edited
  afterwards is refused with a message instead of being rendered wrong.
- Each timeline remembers its own file name and folder. A second timeline in a project starts under its own
  name, in its own folder beside the first one's.
- Fix the waveform failing to draw when clips were ready before the window was shown.

## 1.30

- Thumbnail as the whole video: select a clip and tick "Thumbnail as its whole video" to show its thumbnail instead
  of its video from start to end, in the clip and its teaser (sound unchanged).
- Still video is replaced automatically: before Render or Edit thumbnails, clips whose video is only a still card
  (such as a "thank you for watching" screen) are found and get the thumbnail as their whole video. They are
  marked "whole clip (auto)" in the list, named in the final window and in log.txt; untick the box on a clip to
  keep its video. Find still clips runs the check on demand; "Always replace still video" turns it off.

## 1.29

- Files edited on disk are picked up without restarting: a changed background, character, logo or font is
  redrawn, an edited titles file deals new titles, and a re-exported recording gets fresh screencaps.

## 1.28

- Dark mode: windows no longer open white and then turn dark; they appear once they are fully drawn.
- A new timeline that reuses the name of an old cuts timeline no longer opens as one whole clip; it is cut
  automatically straight away.

## 1.27

- The whole-timeline clip no longer gets a teaser unless you tick "and make a teaser of it too" under Also render
  the whole timeline as one clip (off by default).
- Use the graphics card for teasers and thumbnails (off by default, under Output): encodes on an NVIDIA, AMD or
  Intel graphics card when one works, and falls back to the processor when none does or an encode fails.
  log.txt records which was used.

## 1.26

- Random colour: a Random button beside Fill and Outline in the thumbnail editor gives the selected text a
  random bright, saturated colour (never brown, grey or washed out); Random beside Title colours in the main
  window adds one to the list. The colour picker is the Fill and Outline swatches.
- Thumbnail editor, several at once: Ctrl-click or Shift-click thumbnails to select several; every control then
  applies to all selected (move, size, tilt, colours, text, picture, mirror, reset). With All thumbnails,
  Random colour, New random title and Random character give every thumbnail its own.

## 1.25

- Thumbnail editor: Next character is now Random character. It picks another character picture at random,
  never the one already shown.

## 1.24

- The Auto button in the Audio tracks panel is no longer cut off in dark mode, and the level it found shows
  beside it again.

## 1.23

- Dark mode: tick Dark mode at the bottom right of the Audio Sections window. It applies to every window at
  once and is remembered.

## 1.22

- With thumbnails on, file numbers follow Next TEASER #: clip 5 is "name 5" with "TEASER: 5" on it, and Reset
  to 1 restarts both. Rendering is refused if a file with that name already exists (change the name, the
  folder or the number). Without thumbnails, numbering still continues after the files in the folder.

## 1.21

- Lighter on Resolve during long renders: the script checks every 3 seconds instead of every second, only asks
  about clips that are not finished, and saves Resolve's preferences only when something changed (it used to
  rewrite them every second for the whole render). The helper's FFmpeg work runs at below-normal priority so
  Resolve keeps the machine.
- After Resolve crashes or is closed mid-render, Audio Sections opens again straight away instead of waiting on
  the dead run: the helper finishes the clips that rendered (Stop skips that and opens it now).
- Finish the last batch: running Audio Sections again on the same timeline offers to render the clips that did
  not finish, with the same names, titles and thumbnails, and to make any missing teasers.
- Stop now interrupts a teaser or thumbnail encode within a second, even an hours-long whole-timeline one.
- The progress window grows with long messages so its button stays in view.
- Fix hovering and dragging in the waveform (trimming clip edges, scrolling by drag), which had stopped
  responding.

## 1.20

- Teasers and thumbnails no longer stop partway through a long batch when the script in Resolve stops
  reporting: the helper now finishes each clip as soon as its file is complete, whatever Resolve's script
  says, and keeps going until every clip is done. The script in Resolve also no longer trusts Resolve's
  "rendering in progress" flag to decide the batch is over.
- When Resolve reports a problem, the clips that did render still get their teasers; the window then lists
  what was missing. log.txt records the state of Resolve's render jobs as they change.
- Fallback when Resolve stalls: if no clip makes progress for 15 minutes, or clips fail, the script stops
  Resolve's render and queues the unfinished clips again (finished clips are kept), up to 3 times. Each
  restart is noted in log.txt and shown in the progress window.

## 1.19

- Extra text takes up to 10 lines (a long block shrinks to fit the frame), and a second Extra text element
  with the same settings sits beside it in the Thumbnail panel and the thumbnail editor.
- The thumbnail editor's Back and Done buttons stay visible when its window is short.

## 1.18

- Fix long batches stopping their teasers and thumbnails partway: Resolve can briefly report that nothing is
  rendering between two jobs, which ended the script's wait and made the helper give up while Resolve kept
  rendering. It now waits until every job has finished, failed or been stopped.
- A clip whose teaser or thumbnail fails no longer stops the rest; it is listed when the batch finishes.
- The whole-timeline clip's finishing encode is no longer cut off after an hour (it gets four times its length).
- Thumbnails: several Background pictures and Character cut-outs (transparent PNGs) can be chosen, and one or
  more Title colours; each clip gets one of each at random and keeps it.
- Thumbnail editor: Fill and Outline colours for the title, TEASER label and extra text; a light colour filter
  over the picture; a Character element (drag, size, tilt, mirrored with the thumbnail) with Next character;
  and a picture strip under the preview with your backgrounds, Add picture… and screencaps taken every few
  minutes of the timeline (Each thumbnail: a screencap from its clip).

## 1.17

- The whole-timeline clip no longer shows a TEASER label on its thumbnails and does not take a TEASER
  number. Type a label for it in the thumbnail editor if you want one.

## 1.16

- Also render the whole timeline as one clip: an option under Output adds `name full.mp4` and
  `name fullT.mp4` (the whole timeline, or the whole cuts timeline) with its own teaser and thumbnail.
- Thumbnail editor: double-click the title, TEASER label or extra text, or use the text box, to change its
  words. Title and label text apply to that thumbnail only. New random title picks another line from the
  titles file.

## 1.15

- Fix full clips going dark right after the thumbnail when a clip fade-out was set: the fade started at the
  beginning whenever the file did not record its frame count. Frame counts now fall back to counting.
- Thumbnail .png files are only saved beside the videos when Save as .png is ticked (off by default);
  videos still open on the thumbnail and carry it as their cover.

## 1.14

- Edit thumbnails button opens the layout editor without rendering; titles and layouts set there stay
  with their clips and are used by Render.
- The clip list shows each clip's TEASER number and updates when Next TEASER # changes or is reset.
- Version and Check for updates moved to the bottom-left corner of the Audio Sections window.

## 1.13

- Thumbnail layout editor: with thumbnails on, Render first opens a review of every thumbnail with its real
  title and TEASER number. Drag the title, TEASER label, logo and extra text in a large preview and set
  each one's size, tilt and visibility, for all thumbnails or for one; Mirror flips one thumbnail left to
  right, Reset returns it to the batch layout. The batch layout is remembered per project.
- Logo picture and extra text of up to three lines (Impact, white with a thin black outline) on thumbnails.
  Elements are kept inside the frame.
- Releases run only the Audio Sections tests.
- Next TEASER # in the Thumbnail panel shows where numbering continues, with Reset to 1.

## 1.12

- Thumbnails: pick a background picture and a titles text file. Every clip and teaser opens on a thumbnail
  (background, a random title top-left in pink with a black and a white outline, and "TEASER: N" top-right
  in white with a black and a cyan outline, both in Komika Axis with a soft shadow) for a set number of seconds; set it for all clips or
  per clip, and choose whether full clips show "TEASER: N" too. N counts teasers per timeline. The
  picture is also the MP4 cover and saved beside each video as .png. Fonts default to Komika Axis when
  installed;
  both can be chosen. Preview shows the result before rendering.
- Settings for thumbnails are remembered per Resolve project.
- Pillow is bundled for drawing the thumbnails; numpy is kept out of the build.

## 1.11

- Clip name and export folder are remembered per Resolve project (by its id, so renaming the project keeps
  them) and the project wins over cuts-timeline records and other projects. A project's first run uses
  the project's name and the folder beside the recording.

## 1.10

- Fix Make cuts refusing to build when an audio piece lands a frame or two off ("came out 3769 frames long
  instead of 3767"). Small rounding differences are accepted; only real mismatches are re-placed or stop it.

## 1.9

- Check for updates button in the Audio Sections window, next to the installed version. Updating from
  there closes the window and restarts the helper; anything already in Resolve stays.

## 1.8

- Still images on video tracks no longer collapse to one frame on the cuts timeline: each is turned
  into a video of its item's length (cached; a 3-hour still takes seconds) and placed like footage.
- Undo cuts: deletes the cuts timeline in one click and switches back to your timeline.
- Cuts timeline pieces are measured after placing: media that counts frames at another rate (other frame
  rate, audio-only files) is re-placed at the right length, and a piece that still comes out wrong stops
  Make cuts with a clear message instead of building a timeline with wrong lengths.
- Resolve reports each queued job, and the helper waits up to 5 minutes, so queueing many clips in a big
  project no longer ends in a false "Resolve stopped responding".
- Make cuts saves its request in batches, for checking later.

## 1.7

- Make cuts in Resolve places a blue "Teaser end" marker at the teaser length (30 s) into every clip
  longer than that, so the default teaser end is visible and can be dragged.

## 1.6

- A timeline marker inside a clip on the cuts timeline ends that clip's teaser (no marker: first 30 s).
  The list shows each marked teaser's length and the preview draws it.
- Teasers are cut as soon as each clip finishes rendering, instead of after the whole batch.
- The window says when it is showing the pieces of a cuts timeline rather than automatic cuts.

## 1.5

- Fix "The Audio Sections helper stopped" while the window is open: the heartbeat Resolve checks is
  written from its own thread, so an open error dialog or a busy window no longer looks like a crash.
- Fix missing teasers: an unexpected error in the helper's loop is logged to log.txt instead of
  silently stopping it, so it still sees "render complete" and makes every teaser.
- Error dialogs no longer hold up the helper; Resolve's message also shows in the window's status line.

## 1.4

- The Audio Sections window stays open after Make cuts in Resolve. Load edits from Resolve reads
  your bladed, merged or deleted pieces into the list, and Render renders them from the cuts
  timeline. The stuck "Render your cuts" popup (its button was cut off) is gone.
- Each clip's video and audio pieces on the cuts timeline are linked.
- New setting: fade out the end of each full clip.
- Fix: a render after Make cuts in the same session is no longer missed by the helper.

## 1.3

- Noise-gated recordings no longer shatter into fragments: only dead silence over 3 s ends a
  clip; shorter dead pauses stay inside, and 3-minute cuts trim the dead pause they land in.
- Every setting change re-cuts the preview and clip list immediately (typing, arrows, wheel).
- Pause-only settings are greyed out unless "Also split at pauses" is ticked.
- Saved cutting settings from older versions are reset once; track roles are kept.

## 1.2

- Default: cut only at digital silence and export everything else, however quiet, in clips of
  at most 3 minutes. Speech-pause cutting is now an optional checkbox.
- Short clips are no longer dropped (minimum 1 s); their teaser is the whole clip.
- Make cuts in Resolve: build a "(cuts)" review timeline to blade, merge or delete pieces, then
  run Audio Sections on it to render each piece and its teaser.
- The minimum-length setting is reset to 1 s, replacing the old saved 30 s value.

## 1.1

- Export quiet stretches longer than 45 s as their own clips (with teasers), so only short
  pauses are cut and the track is exported nearly intact.
- Hard-cut dead silence (every track below -80 dBFS for 0.5 s or more) out of every clip.
- Log each run (render request, Resolve finished, teasers made, errors) to log.txt.

## 1.0: GitHub releases and updates

- Publish builds as GitHub releases (release.ps1). The helper checks for newer releases and
  offers a one-click Update, verified against GitHub's published SHA-256 before installing.

## Multi-track rewrite

- Cut the open timeline instead of one source file, with any number of video and audio tracks.
- New Audio Sections window: Primary/Background track roles, per-track silence levels with
  auto-detection, live preview, zoom, frame-snapped trims and per-clip skip.
- Detection uses 20 ms RMS envelopes rebuilt from each track's clips and channel routing, with
  padding, click rejection and adjustable split length, instead of silencedetect on all streams.
- Render full clips directly from the timeline with in/out marks, so every track, effect and
  mix is kept. Cut teasers from the rendered clips with FFmpeg and check frame counts.
- Cap clip length (default 3:00): cut at the quietest point in the last 30 seconds before it,
  continuing the rest as the next clip.
- Remove the generated per-clip timelines, the old companion app and the Console workflow.

## Compact distribution

- Combine installer and helper into one executable, sharing the Python/Tk runtime.
- Reuse installed FFmpeg/FFprobe or download a verified release during setup.
- Keep media processing offline after installation, with no typed commands.
- Retain the full offline package as an alternative.
- Add dependency discovery, checksum, archive handling and offline-runtime tests.

## Native Sort and Render integration

- Add a one-time installer and a native Workspace/Scripts command.
- Scan the selected project recording and automatically render new teaser/full pairs.
- Add quiet Windows startup helper, progress, cancellation and automatic numbering.
- Use a tested shared Documents folder and handle empty Fusion preference returns.
- Verify completed native-menu renders, exact teaser duration and decoded picture/audio fades.
- Correct the earlier claim that Free-edition Scripts-menu execution was ignored.

## Project-aware update

- Fixed the Free-edition crash caused by the absent Lua io library.
- Fixed Native H.264 quality-setting rejection by retaining the verified High preset.
- Fixed the one-frame-short teaser discovered in live Resolve queue verification.
- Reuse existing project media and group generated timelines in an Audio Sections bin.
- Connect a project once, then analyze and queue with short Console commands.
- Bundle the verified export preset and add project handoff regression tests.

Historical validation for this earlier companion build covered queue creation,
source reuse, fade settings and High quality. The native update above replaces
its Console workflow and adds completed-render verification.

## Initial local build

- Offline audio-gap scanning with adjustable silence threshold and minimum gap.
- Paired 30-second teaser and full-clip timelines and Resolve render jobs.
- Optional native audio and video teaser fade-out.
- Original-filename numbering, High render quality, collision checks and rollback.
- Portable Windows package and Free-edition internal Lua Console workflow.

Verified with synthetic media, Lua 5.1 simulation and desktop flow tests.
Live Resolve queue/render verification remains outstanding.
