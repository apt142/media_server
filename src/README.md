# The unattended disc pipeline

This is the rebuild that aims at one goal: the only things you do by hand are
putting a disc in and taking a disc out. Everything else — identifying the
disc, ripping it, transcoding it, moving it to the external drive, cleaning up
— happens on its own.

The shell scripts in the parent folder still work and are unchanged. This
folder is the new effort, and it does not replace them yet.

## Why it is split in two

Ripping and transcoding have completely different bottlenecks:

| Stage | Time per Blu-ray | Bound by |
|---|---|---|
| Rip (MakeMKV decrypt) | 25–40 min | the optical drive |
| Transcode (HandBrake) | 2–3 hrs | the CPU |

Transcoding is roughly four to five times slower than ripping. If the two run
as one linear job, the drive sits idle for hours while a film encodes, and you
can only feed it one disc every three hours.

Splitting them means the disc pops out as soon as the decrypt finishes, and the
transcode joins a queue that grinds through the backlog on its own. You can
feed discs back to back all afternoon and let the machine catch up overnight.
That split is the reason this exists, and everything else here follows from it.

## How a disc moves through

```
  disc in  →  rip (fast)  →  eject  →  transcode (slow)  →  deliver  →  clean up
                  │                          │                 │
               staged                     encoded          delivered
```

Every disc is a row in a SQLite catalog, and it is always in exactly one state:

| State | Meaning |
|---|---|
| `staged` | Ripped and sitting on the staging disk, waiting its turn to transcode |
| `encoding` | A worker has claimed it and is transcoding it now |
| `encoded` | Transcoded, waiting for the library drive to be available |
| `delivered` | On the library drive, staging copies removed |
| `failed` | Something went wrong. The disc can be re-inserted to try again |
| `needs_review` | Could not be identified confidently and needs you to decide |

The catalog lives on the **staging** disk, not the library disk, so unplugging
the external drive never takes the queue with it.

## Setup

### 1. Write a config file

From the repo root:

```sh
./media-server init-config
```

That writes `~/.config/media-server/config`. Edit it to point at your two
folders:

```sh
# Where rips are staged while they wait to be transcoded. This disk takes the
# churn, so give it room for the backlog rather than for the whole library.
STAGING_ROOT=/Users/you/Media/Rips

# Where finished files are delivered. Point this at the external drive. When it
# is not mounted, finished jobs wait here until it comes back.
LIBRARY_ROOT=/Volumes/MediaDrive/Media
```

The file is deliberately kept outside the repo, since the paths are specific to
your machine and should not be committed.

Both settings can also be given as environment variables, which win over the
file. That is handy for a one-off run against a different drive:

```sh
LIBRARY_ROOT=/Volumes/OtherDrive ./media-server status
```

### 2. Choose where staging lives

Staging needs room for the **backlog**, not the library. A Blu-ray rip is
roughly 40 GB, so ten queued discs is about 400 GB.

Put staging on the internal SSD if you have the room. It is faster, and it
keeps the external drive from having to serve Plex, accept a rip, and feed a
transcode at the same time — three things competing for the same disk heads
will make playback stutter.

A disc's folder under `Rips/raw` is named after the disc, so every attempt at
one disc uses the same folder, and the rip empties it before writing. That is
not tidiness: the encoder transcodes everything it finds in the folder rather
than a list of files, so a truncated file left by a rip that died with the
drive would be transcoded ahead of the rip that replaced it. Nothing else
clears it, because `--again` clears staging by looking up the earlier job, and
an attempt that never finished recorded none.

### 3. Check it

```sh
./media-server status
```

```
Folders
  Staging : /Users/you/Media/Rips
            455.4 GB free of 926 GB (51% used)
  Library : /Volumes/MediaDrive/Media  (mounted)
            1802.1 GB free of 3726 GB (51% used)

Backlog
  3 disc(s) holding 94.0 GB in staging

Queue
    2  staged        ripped, waiting to be transcoded
       #7    Iron Man 2 And Thor
       #8    The Matrix
    1  encoded       transcoded, waiting for the library drive
       #6    Knives Out
```

Delivered films are listed too, but only the last five of them. That pile only
ever grows, and status is for seeing what is moving right now.

## Commands

| Command | What it does |
|---|---|
| `watch` | Rips every disc put in the drive, until stopped |
| `rip` | Rips the disc in the drive, records the job, ejects the disc. `--again` redoes a disc already ripped, `--double-feature` says the disc holds two films, `--as-show`/`--as-film` overrule what it looks like, `--title`/`--season` name it |
| `scan` | Says what the disc is and lists its titles, without ripping |
| `encode` | Transcodes the ripped backlog and delivers it. `--one` does a single job, `--forever` keeps going |
| `status` | Both folders, free space on each, backlog size, queue depth |
| `queue` | Lists the discs still on their way through, with size and state |
| `attention` | Lists jobs that stopped: failed, or needing a decision |
| `deliver` | Moves everything finished onto the library drive |
| `forget <id>` | Drops a job so its disc stops counting as a duplicate |
| `config` | Shows the resolved folders |
| `refresh-key` | Fetches MakeMKV's current beta key and registers it |
| `init-config` | Writes a starter config file |
| `install-agents` | Runs `watch` and `encode --forever` as background services |
| `uninstall-agents` | Stops those services and removes them |

All of them run through `./media-server` at the repo root, which is a thin
wrapper around `python3 -m media_server`. Nothing needs installing and there
are no third-party dependencies — it is Python's standard library throughout.

Commands that only read (`status`, `queue`, `attention`, `config`) create
nothing, so they are safe to run before anything is set up.

## Ripping a disc

Put a disc in and run:

```sh
./media-server rip
```

It reads the disc, works out whether it holds a film or episodes, decrypts what
is worth keeping into staging, records the job, and ejects the disc. Nothing
asks you a question along the way.

```
  MakeMKV v1.17.7 darwin(arm64-release) started
Disc label: "FIREFLY_S01_D2"
This looks like a TV disc: 4 titles run at episode length, and the label
"FIREFLY_S01_D2" carries a season number.
Reading title 0, 0:44:01, 1.5 GB, VTS_01, title_t00.mkv
Reading title 1, 0:43:58, 1.5 GB, VTS_02, title_t01.mkv
Reading title 2, 0:44:10, 1.5 GB, VTS_03, title_t02.mkv
Reading title 3, 0:43:45, 1.5 GB, VTS_04, title_t03.mkv
Ripped 4 title(s) as job #2. The disc is out and the transcode is queued.
```

To look before you leap, `scan` does the same reading and prints the titles
without touching the disc otherwise — the equivalent of the old
`./scripts/rip-dvd.sh --list`.

### What gets ripped

On a **film** disc: the film, plus everything on the disc worth keeping beside
it. A commentary version and the featurettes land inside the film's own folder
using Plex's naming for extras, so the library holds one District 9 with its
extras attached rather than several District 9s you have to tell apart by
playing them.

```
Movies/District 9 (2009)/District 9 (2009).mkv
Movies/District 9 (2009)/Other/Commentary.mkv
Movies/District 9 (2009)/Behind The Scenes/Title 02 (42m).mkv
Movies/District 9 (2009)/Featurettes/Title 05 (12m).mkv
```

The decision for each title is made from three numbers — how long it runs, how
big it is, and whether MakeMKV flagged it as the main feature — because that is
everything a scan carries. Nothing on the disc says "Deleted Scenes".

| What the title looks like | What it is taken as |
|---|---|
| MakeMKV's main-feature flag, else the longest | the film |
| The film's length, within three seconds | `Other/Commentary` |
| 65 minutes or more, but not the film's length | `Other/Feature Length Title NN` |
| 30 minutes to 65 | `Behind The Scenes/` |
| 5 minutes to 30 | `Featurettes/` |
| Under 5 minutes | left on the disc |

Two titles of the same length are told apart by **size**: the commentary
version is the same picture with another audio track laid over it, so it is
always the larger file. Deciding on length instead let two seconds of closing
logo choose which District 9 went into the library as the film.

The five minute floor is what keeps menu loops, studio stings and FBI warnings
out. It also drops trailers, which are not worth the shelf space.

Extras are named with their runtime — `Title 05 (12m)` — because that is the
only thing that distinguishes one from another without playing it. Rename them
in the library whenever you like; Plex reads the folder, not the file name.

Three flags adjust all of this when you already know what is on the disc:

```sh
./media-server rip --double-feature      # two films, not a film and a commentary
./media-server rip --main-feature-only   # the film alone, no extras
./media-server rip --min-minutes 90      # raise the bar for what counts as a film
```

**`--double-feature` is the one worth remembering.** Without it, a second title
of film length is read as the commentary version or an alternate cut and filed
as an extra. That is the right guess nearly always, but a disc really holding
two films gets the second one buried in the first one's extras, so the rip says
so rather than letting it pass:

```
Title 01 runs past 65 minutes, so this could be a film rather than an extra.
If the disc really holds two films, rip it again with --double-feature.
```

With the flag, every feature-length title becomes a movie of its own:

```
Movies/Iron Man 2 And Thor - feature1/Iron Man 2 And Thor - feature1.mkv
Movies/Iron Man 2 And Thor - feature2/Iron Man 2 And Thor - feature2.mkv
```

Sharing a folder is what makes Plex stack files into one long film, so they get
one each. They are numbered in disc order, which is what lets you tell them
apart: play a few seconds of each and rename. No extras come off a disc read
this way, because an extra belongs to one of the two films and nothing in a
scan says which.

On a **TV** disc, every title of episode length. Anything shorter is a menu
loop or a trailer and is left behind.

A **double-length pilot or finale** counts too. Firefly's first disc opens with
an 88 minute episode sitting next to 44 minute ones, and dropping it does more
damage than losing one file: every episode after it shifts up a number, so the
disc is delivered mislabelled rather than merely incomplete.

What that has to avoid is the **"play all"** title some discs carry, which runs
the length of every episode put together and would deliver the whole disc
twice. So the ceiling is a multiple of *this disc's own* episodes — two and a
half times the longest ordinary one — rather than a fixed length:

| Titles on the disc | Longest ordinary | Ceiling | Taken |
|---|---|---|---|
| 88, 44, 44 min | 44 | 110 | all three — the 88 is the pilot |
| 176, 44, 44, 44, 44 | 44 | 110 | the four 44s — the 176 is a play-all |

The case it cannot tell apart is a disc holding exactly two episodes plus a
play-all, where the play-all is the same length as a double pilot. There the
extra file is taken, on the grounds that deleting one is cheaper than noticing
a missing episode six months later.

The rip says so when it makes this call:

```
Title 0 runs 88 minutes, longer than the rest. Taking it as a double-length
episode rather than skipping it.
```

Note that this ceiling is only about **what to rip**. The film-or-show question
uses a flat 65 minute cut-off and always will, because raising it there would
read a double feature — two 72 minute B-movies — as a pair of episodes.

### A disc that offers the same film more than once

Some DVDs are multi-angle, and MakeMKV lists every angle as its own title.
From a scan they are indistinguishable — the same runtime to the second and
the same size:

```
TITLE  LENGTH     SIZE      SOURCE         FLAG   NAME
0      2:04:09    6.8 GB                   -      title_t00.mkv
1      2:04:09    6.8 GB                   -      title_t01.mkv
```

Taking both put A New Hope in the library three times. Because the copies land
in one folder as `- part1`, `- part2` and `- part3`, Plex stacks them and plays
them back to back, so the film appears to restart after the credits.

Titles matching **to the exact second and the exact byte** are treated as one,
and the first is taken:

```
Skipping 2 title(s) that match another to the second and to the byte, so the
disc is offering the same thing more than once.
```

Both halves of that rule are load-bearing.

The exact second keeps genuine double features intact. Two different films
share a runtime only by coincidence, and never that precisely — the pair on one
reissue disc run 1:12:04 and 1:12:40, and both are still taken.

The exact byte keeps commentary cuts from eating the film. A commentary cut
runs the feature's exact length and differs only in carrying another audio
track, so it is the same length and a little larger:

```
TITLE  LENGTH     SIZE      SOURCE         FLAG   NAME
0      1:52:31    22.5 GB                  -      Blade Runner_t00.mkv
1      1:52:31    25.1 GB                  -      Blade Runner_t01.mkv
```

Matching on runtime alone collapsed those to one, and "keep the largest"
then reliably kept the commentary and threw the film away. Both are kept: the
smaller as the film, the larger as `Other/Commentary` beside it.

A title whose size the scan did not report matches nothing, not even another
title of unknown size. Two unrelated eight minute featurettes would otherwise
look like the same featurette twice.

### When a disc stops the drive part way through

The sign is `Device not configured` against `/dev/rdiskN`, with no read error
anywhere in the output. That is not a bad read. The device node stopped
existing, which means the drive dropped off the bus mid-rip.

Reading a title is one long continuous read, so a disc that upsets the drive
64 minutes in fails there every time — each attempt starts from the beginning
and arrives back at the same place. Running it again cannot help.

`--try-harder` copies the whole disc first and reads the titles out of the
copy:

```sh
./media-server rip --try-harder
```

It is deliberately not the default. A copy needs room for the *entire* disc,
about 45 GB for a Blu-ray, on top of the rip and the encode that follow, and
almost every disc rips fine without it. The space is checked before anything
starts, and the copy is deleted as soon as the titles are out of it — including
when the rip fails, so a dead attempt cannot leave 45 GB behind.

The disc is still identified and named from the drive, so the fingerprint,
label and season all match what a normal rip would have recorded. Only the
titles come from the copy.

If the copy itself cannot be made, that is reported rather than worked around:

```
Could not copy the disc. The drive stopped answering part way through, rather
than reporting a bad read.
```

A copy that lost a file is refused rather than ripped from, because MakeMKV
finishes one and calls it done:

```
Backup done but 1 files failed hash check
```

A disc's titles are assembled from its streams, so a copy missing one stream
does not offer a shortened film — it does not offer that film at all. What is
left is the extras, which look exactly like an ordinary disc. Taken at its
word, Fury Road came out as a 28 minute special feature filed under the name
and year of the film. `is_copy_unfinished` looks for MakeMKV saying "done" over
the top of a file it lost, and stops there.

At that point the drive has usually hung and wants unplugging. For a disc that
will not survive even a copy, `scripts/rescue-disc.sh` images it in resumable
passes instead — see the main README — and `rip --from-image` takes it from
there:

```bash
./media-server rip --from-image ~/Media/Rips/images/"Red Sparrow.iso"
```

`MakeMkv.reading_image` points the same reader at `iso:<path>` the way
`reading_from` points it at a copied folder, so the whole of `RipWorker` runs
unchanged and the rescued disc is recorded like any other. The one thing that
does change is the drive: it is never opened, because the disc that was read is
not the one sitting in it. `--from-image` and `--try-harder` are mutually
exclusive, since copying something that is already a copy would send MakeMKV
back to the drive to do it.

### Overruling the film-or-show call

Some discs give it nothing to work with. A miniseries whose episodes each run
past feature length, on a disc whose label says nothing about a season, looks
exactly like a disc of films — because by every signal available, it is one.

```sh
./media-server rip --as-show   # these are episodes, whatever they look like
./media-server rip --as-film   # this is a film, whatever it looks like
```

They compose with the other flags, so `rip --again --as-show` redoes a disc
that came out wrong the first time.

Being told changes the selection rule as well as the label, which is the part
that matters. The same disc, both ways:

```
$ ./media-server rip
This looks like a film: the longest title runs 210 minutes, and nothing else
on the disc is episode length.
4 titles run past 65 minutes, so this looks like a double feature.
  Movies/Band Of Brothers - feature1/Band Of Brothers - feature1.mp4
  ... four of them, including the 3.5 hour "play all"

$ ./media-server rip --as-show
Treating this as a TV disc because you said so.
  TV/Band Of Brothers/Season 01/Band Of Brothers - s01e01.mp4
  TV/Band Of Brothers/Season 01/Band Of Brothers - s01e02.mp4
  TV/Band Of Brothers/Season 01/Band Of Brothers - s01e03.mp4
```

The play-all is still left behind. Being told a disc holds episodes is not
permission to deliver it twice.

### Naming a disc whose label is no help

Volume labels are abbreviated, misspelled, and sometimes just `DVD_VIDEO`.
Nothing later in the pipeline can recover a name the disc never carried, so it
can be given at rip time:

```sh
./media-server rip --as-show --title "Band of Brothers" --season 1
./media-server rip --title "The Shape of Water"          # films too
```

`--season` matters more than it looks. A label with no season in it falls back
to season one, so without it a disc of season two is filed as season one and
overwrites it episode for episode. A season given for a disc being ripped as a
film is reported rather than quietly dropped.

Episode numbers continue across the discs of a season on their own: disc two
starts where disc one stopped, counted from what is already in the catalog.
That lookup ignores case, so a disc named off its label as `Band Of Brothers`
and the next typed by hand as `Band of Brothers` still number continuously
rather than restarting at one and overwriting.

The **folder** name is whatever you typed, though, so it is still worth
spelling a show the same way each time.

### When a title will not decrypt

It is reported and skipped, and the rest of the disc carries on. One bad
episode should not cost you the other five. If *every* title fails, no job is
recorded and the staging folder is cleaned up, so a failed disc leaves nothing
behind to confuse the queue.

MakeMKV ends every failure with the same "0 titles saved" line whatever went
wrong, so the reason is read out of the messages above it and said plainly:

| What the messages say | What it means |
|---|---|
| `L-EC UNCORRECTABLE`, `MEDIUM ERROR` | The drive read the disc and the data was bad. A damaged patch — clean the disc from the centre outwards |
| `ipc/send`, `Device not configured` | The drive stopped answering entirely. Either this disc makes the drive give up, or the cable and power need looking at |
| `evaluation period has expired` | The key needs updating |

The difference between the first two matters more than it looks. A medium
error means the drive tried and the disc lost; a device that stopped being
configured means the drive never reported trouble at all, it just went away.
Cleaning a disc fixes one of those and not the other.

Anything not on this list falls back to pointing at the raw messages. Guessing
at wording MakeMKV might use would mean confidently naming the wrong cause,
which sends you off fixing something that was never broken.

### What each ripped file is, remembered from rip to delivery

The rip is the only part of the pipeline that ever sees the disc, so it is the
only part that can say which file is the film and which is the making-of. The
transcode happens hours later and delivery later still, so that answer is
written into the job's `title_roles` column rather than worked out a second
time from the files, which by then carry nothing but a title number.

`TitleRole` is deliberately small — a Plex extras folder, a name, and a feature
number — and lives in its own module so neither side has to import the other:
the catalogue stores one without knowing what MakeMKV is, and `library_layout`
builds a path from one without knowing what a disc is.

The plan is matched against the files **by position**, so it is only used when
there is one of each. A plan that disagrees about how many files there are is a
plan about some other rip, and following it would rename everything after the
first disagreement. The fallback is what the pipeline did before any of this
existed: one file is the film, several are a double feature. That is the right
reading of a job recorded by an older version, where a second feature-length
title was the only reason to produce a second file at all.

Keeping the two lists in step is why `RipAttempt` records a role alongside each
file rather than beside the planned titles. A title that will not decrypt is
skipped, and appending to only one of the two lists would shift every role
after it and name the making-of after the film.

A show records no roles. Episodes are placed by episode number, so a row of
empty roles would be a plan that says nothing while looking like one that says
something.

The staging folders are `title-000`, `title-001` and so on, and the width of
that number is load bearing. `raw_files_in` sorts the folder names rather than
the numbers in them, so at two digits `title-100` sorts between `title-1` and
`title-2` and every file after it is named after some other title's job. A
Blu-ray buried in decoy playlists really does run past a hundred titles.
`TITLE_NUMBER_DIGITS` is the one place that decides it, and a test pins the
99-to-100 boundary so narrowing it fails rather than quietly reshuffling a
library.

### A film that will not decrypt, on a disc whose extras will

Ripping extras introduced a failure that could not happen before. A film that
would not decrypt used to mean no files at all, and the rip said so. Now the
featurettes still come off, so the same disc would report two titles ripped
and a transcode queued, for a disc that never handed over the one thing
anybody wanted.

The end state is worse than the message. Plex reads a folder holding extras
and no film as nothing at all, so those files would be transcoded, delivered,
and never appear anywhere.

So a film job whose every ripped title is an extra is recorded as
`NEEDS_REVIEW` instead of `STAGED`. That keeps it out of the encode queue,
puts it in `attention`, and says what the choices are:

```
The film would not decrypt, but 2 of its extra(s) did. The disc is out, and
job #4 is being held rather than transcoded: extras with no film to sit beside
are invisible in Plex. Try the disc again with --again, or --try-harder, or
drop the job with: ./media-server forget 4
```

Losing an extra is not worth holding a job over, and a TV disc never is: a
show carries no roles, and a disc missing an episode is still a disc worth
transcoding.

### Subtitles are decided at rip time and remembered

```sh
./media-server rip                  # keeps every subtitle track
./media-server rip --no-subtitles   # drops them, allows MP4
```

Keeping them is the default, which makes the asymmetry the point: a rip that
skipped the subtitles needs the disc back in the drive, while a rip that took
them costs a few megabytes per track and nothing at playback, because none of
them is switched on. `RipSettings.is_keeping_subtitles` carries that default;
`RippedDisc` and the column still default to off, so the policy lives at the
edge and storage stays neutral about it.

The subtitles are HandBrake's business, but the flag is on `rip`, because the
decision belongs to the disc and the disc is gone by the time the encoder gets
there. The queue is a backlog, not a pipeline: a Japanese film ripped tonight
may be transcoded tomorrow with ten other discs between. So the answer is
written to the job's `is_keeping_subtitles` column and `EncodeWorker` reads it
back off the job rather than being configured once for everything.

`EncodeWorker` still takes `is_keeping_subtitles` in its constructor, which now
serves as the fallback for a job that asked for nothing. That parameter had
been there all along with nothing ever passing it, which is why no disc had
ever come out with subtitles despite MakeMKV keeping every track.

A job recorded before the column existed reads as off and is transcoded that
way, defaults notwithstanding. The job is the record of what was asked for, and
rewriting it to match a default chosen afterwards would make it something else.
Anything already sitting in the queue therefore keeps the old answer; only
re-ripping changes it.

The flag takes no languages. `--all-subtitles` matches any language when it is
given no `--subtitle-lang-list` to narrow it, so every track on the disc comes
across. Naming languages would mean guessing at rip time what a disc carries,
and the two outcomes are not comparable: guessing wrong means putting the disc
back in the drive, while guessing generously costs a few megabytes of PGS.

Carrying them forces MKV, since MP4 cannot hold the bitmap subtitles a disc
actually contains.

### Why no subtitle track is flagged default

Disc subtitles are pictures rather than text: PGS on Blu-ray, VobSub on DVD. No
Roku can draw either — it is a missing renderer, not a bitrate problem, so no
model and no firmware changes it. Plex's only recourse is to burn a switched-on
track into the video, which turns a direct play into a full transcode for the
length of the film.

That is a reasonable price for the one film you need to read, and a bad one for
every disc that merely happens to carry subtitles. So `--subtitle-default none`
is passed and the choice is left to the Plex menu, where it costs nothing and
can be changed. `none` is said out loud rather than omitted, because HandBrake
picks a default of its own otherwise.

There is a real way to get subtitles a Roku draws natively, which is to OCR the
bitmaps into SRT text. Nothing here does that yet; see the root README.

### Adding a column to a catalogue that already has jobs

`is_keeping_subtitles` and `title_roles` both arrived after the catalogue had
hundreds of jobs in it.
`CREATE TABLE IF NOT EXISTS` does nothing to a table that already exists, so
`ADDED_COLUMNS` lists the columns added since and `_add_missing_columns` checks
`PRAGMA table_info` on every open and issues the `ALTER TABLE`. Anything added
to the table from here needs a line there too, with a default, so the jobs
already recorded can answer for themselves.

### Why the transcoder renews the MakeMKV key

MakeMKV is free while in beta on a key that is posted publicly and rotates
roughly every two months. When it lapses MakeMKV stops ripping, and what
reaches the operator is a failed rip rather than a sentence about
registration — a small chore with an annoying failure, and a wide gap between
the two.

So `encode` tops it up, which looks like the wrong place because transcoding
never touches MakeMKV. The question is which command can. Ripping cannot: by
then the disc is in the drive and a lapsed key has already become a failed
rip. The encoder runs unattended, runs often, and has hours to spare, so it is
the one that can notice in time for the next disc rather than after it.

Three things keep it from being a liability in that path:

- **It cannot fail an encode.** Every path out of `MakeMkvRegistration` ends in
  a message. A forum that will not answer leaves the installed key alone, the
  same bargain `film_lookup` makes with Wikidata.
- **It is throttled** to one check every `HOURS_BETWEEN_CHECKS`, recorded in a
  stamp file beside the catalog. The encoder's launchd agent restarts on a 30
  second throttle, so an unthrottled check would become a web request every 30
  seconds against a forum that is doing us a favour.
- **It will not write while MakeMKV is running.** MakeMKV rewrites its whole
  settings file from memory when it exits, so an edit made while the watcher
  is mid-rip would be silently undone. It says so instead.

`status` answers from the stamp file rather than the network, so it stays fast
and works offline. The key is abbreviated there because the line gets read over
someone's shoulder.

The parser takes the key by its shape (`T-` and sixty-odd base64url characters)
rather than by the page's markup, so a forum redesign costs nothing, and a miss
leaves the old key in place rather than writing something that is not a key.
The expiry is kept as prose — "end of November 2026" — because that is what the
source says, and turning it into a date would invent a precision it lacks.

### Titles are provisional for now

The job is named from the disc label with the bookkeeping stripped off, so
`FELLOWSHIP_EE_D2` becomes "Fellowship", part 2. That is good enough to keep
the queue readable, but it is not a real lookup yet — wiring in the Wikidata
and TVmaze searches is still on the list below.

A bare number is kept on a film and dropped from a show, because `IRON_MAN_2`
is a sequel and `FIREFLY 2` is a disc. Getting that backwards would hand Plex
"Iron Man" for an Iron Man 2 disc, which matches something real and wrong.

## Transcoding the backlog

```sh
./media-server encode
```

That works through everything ripped, one job at a time, writing each into
staging already shaped like the library and then moving it onto the library
drive **before starting the next one**. `--one` does a single job if you would
rather not commit the machine to the whole queue.

Delivering per job rather than at the end of the queue is what keeps the
staging disk from filling up. A finished Blu-ray is tens of gigabytes, and a
five-disc backlog takes most of a day to work through; holding all of it until
the last disc finishes is how a staging disk with room to spare runs out.

Delivery also runs before the first transcode and when there is nothing to
transcode at all, so work held back by an unplugged drive goes out the next
time you ask for anything.

```
Transcoding The Matrix
  wrote Movies/The Matrix/The Matrix.mp4
Transcoding Firefly
  wrote TV/Firefly/Season 01/Firefly - s01e01.mp4
  wrote TV/Firefly/Season 01/Firefly - s01e02.mp4
```

`./media-server deliver` does the moving on its own if you ever want it
separately, which is mostly useful for flushing a backlog after plugging the
drive back in.

Expect **two to three hours per Blu-ray** on an 8-core M1 Pro. That is the
whole reason ripping and transcoding are separate: the disc came out hours ago.

### Quality settings, and why they are what they are

Both presets are the "Super HQ" family, so a Blu-ray is treated at least as
carefully as a DVD. The plain `HQ 1080p30 Surround` preset is RF 20 on x264
`slow`, against RF 16 `veryslow` for DVDs — which encodes the *higher* quality
source less carefully than the lower quality one.

A Blu-ray gets `slow` rather than the preset's own `veryslow`. RF is the
quality target; the speed preset only decides how long x264 spends hitting it
in fewer bits, so it buys a smaller file rather than a better picture. On this
hardware `veryslow` costs five to seven hours per Blu-ray against two to three
for `slow`, for roughly 5–10% less file size. A DVD is a sixth of the pixels
and nowhere near those hours, so it keeps `veryslow`.

DVDs are also encoded at RF 13 rather than the preset's 16, and with x264's
`film` tune. A whole DVD is a few gigabytes, so the size a few RF steps costs
is not the constraint it is on a Blu-ray, and the `film` tune eases off the
deblocking filter that otherwise reads grain as compression noise and smooths
it away. Blu-ray is left on its preset's own figures; they have not been looked
at the way these have.

### Why DVDs are detelecined

This is the one that was actually wrong, rather than merely conservative.

An NTSC DVD of a film is not 30fps video. It is 23.976fps film with 3:2
pulldown laid over it to reach 29.97, which leaves two frames in every five
holding fields from two *different* film frames. The preset turns on comb
detection and `decomb`, but ships with detelecine off, so those frames were
read as interlacing and handed to decomb — which interpolates a new picture.
Roughly 40% of the frames in every DVD rip were invented, standing in for
original frames that were sitting on the disc the whole time.

`--detelecine` reverses the pulldown and recovers the film frames themselves.
It runs ahead of decomb in the filter chain, so by the time comb detection
looks there is nothing left to find.

HandBrake's note on the filter is that it drops the duplicated frames to get
back to 23.976 *"unless you specify a constant framerate"*, which `--cfr` does.
So the output stays 30fps and the duplicates stay in. They cost almost nothing
to encode — a duplicate frame is a few skip blocks — and the frames that are
left are the real ones.

A DVD that is genuinely 30fps video rather than telecined film has no pulldown
pattern to find, so this does nothing to it and decomb still handles it the way
it did. That is why it is on for every DVD rather than only for films: there is
no case where it makes things worse, so nothing has to guess which kind of disc
it is looking at. Blu-ray is already progressive and already at the film's own
rate, so it is left alone.

Profile and level are pinned explicitly rather than left to the preset. The
Roku decodes H.264 in hardware and refuses anything past High profile at level
4.0 for 1080p or 3.1 for 480p — most easily broken by x264 keeping more
reference frames than the level allows. Overriding one video setting on the
command line can leave HandBrake applying its own defaults for the rest, which
is exactly how a rip ends up buffering and then erroring on the Roku.

### Episode numbering across discs

Disc two of a season has no idea it is disc two. The episode number to start at
is worked out when the disc is ripped, from what the catalog has already
recorded for that show and season, and stored on the job. So disc one produces
`s01e01`–`s01e04` and disc two carries on at `s01e05` without being told.

## Running it hands-off

The commands above all do one thing and stop. Two of them can instead be left
running, which is what turns this from a set of tools into the thing it is
meant to be: put a disc in, wait for it to come out, put the next one in.

```sh
./media-server install-agents
```

That writes two launchd agents, starts them, and starts them again at every
login. From then on nothing needs typing.

| Agent | Runs | Does |
|---|---|---|
| `com.mediaserver.watcher` | `watch` | Rips each disc as it goes in, then ejects it |
| `com.mediaserver.encoder` | `encode --forever` | Transcodes the backlog and delivers it |

Watch them work:

```sh
tail -f ~/Library/Logs/media-server/watcher.log
tail -f ~/Library/Logs/media-server/encoder.log
```

`./media-server uninstall-agents` stops both. Every command still works by
hand whether the agents are running or not.

### Why agents rather than daemons

A `LaunchDaemon` starts at boot with no logged-in user. MakeMKV wants a user
session to run in, so a daemon would start dependably and then fail to rip
anything. A `LaunchAgent` starts at login instead, which on a machine that logs
itself in comes to the same thing without the problem.

Two details the agents carry that are easy to miss when writing a plist by
hand. Homebrew is put on the `PATH` explicitly, because launchd starts agents
with a bare path that has no `/opt/homebrew/bin` in it and `HandBrakeCLI`
would be missing even though it runs fine from a terminal. And the encoder runs
under `caffeinate -i`, because a Blu-ray takes two to three hours and an idle
Mac will otherwise go to sleep in the middle of one.

### The watcher only acts on a disc arriving

A rip starts when the drive goes from empty to holding something, not whenever
a disc happens to be present. That distinction matters: the rip worker ejects
when it finishes, so if an eject ever failed, a watcher keyed on presence would
rip the same disc over and over. Keyed on the change, a stuck disc is ignored
until a person takes it out.

The drive is given fifteen seconds to spin up before anything reads it.
`drutil` reports a disc the moment the tray closes, well before the table of
contents is readable, and scanning that early fails on a disc that is perfectly
fine a few seconds later.

### A disc that fails stays in the drive

A disc popping out means the pipeline is finished with it. Ejecting a disc that
failed would use the same signal for two opposite outcomes, so a disc that
needs a person stays where it can be seen. The reason is in the log and in
`./media-server attention`.

### The watcher stops accepting discs before staging fills

Ripping outruns transcoding by four or five to one, so a stack of discs will
fill the staging disk long before the encoder catches up. When free space drops
below 60 GB, the disc in the drive is held rather than refused: it stays put and
is picked up on a later pass, once the encoder has drained some of the backlog.
A full disk costs you time instead of attention.

`watch --max-discs 5` adds a second limit on the number of discs waiting,
which is the more predictable of the two if you would rather not think in
gigabytes.

## Things worth knowing

### The same disc twice is ignored

Each disc gets a fingerprint built from its label **and** the lengths of the
titles on it. The label alone is not enough — plenty of discs are stamped
`DVD_VIDEO`, and a season box set often uses the same label on all five discs.
Adding the title lengths tells those apart, while the same disc always
fingerprints identically.

Re-inserting a disc you have already ripped is recognised and skipped. A disc
whose last attempt **failed** is not treated as a duplicate, because
re-inserting it is exactly how you retry.

When the first attempt went through but was not good enough to keep, `--again`
overrides the check:

```sh
./media-server rip --again
```

That throws away the first attempt's record and its staged files, then rips the
disc fresh. A job that is **being transcoded right now** is refused instead:
deleting its files out from under the encoder would fail the transcode rather
than redo it, so let it finish or stop the encoder first.

Anything already delivered to the library is left where it is. The new rip
writes to the same paths and replaces it as it lands, which does mean that if
the second attempt produces *fewer* files than the first — `--main-feature-only`
after a double feature, say — the extra file from the first attempt stays in the
library until you delete it.

### An unplugged drive never loses work

When a transcode finishes and the library drive is not mounted, nothing fails.
The job stays in `encoded` and is retried on the next delivery pass. Plug the
drive back in, run `encode` or `deliver`, and the backlog flushes.

"Not mounted" means the whole of `LIBRARY_ROOT` is not there as a directory,
not just the volume. A drive that is plugged in but has no library folder on it
yet is indistinguishable from an absent one, so the path being looked for is
printed alongside the message. If it is a folder you have not created yet,
`mkdir -p` it once and the holds clear.

### A crash cannot leave a half-file in your library

Staging and the library are usually different volumes, so a move between them
is really a copy followed by a delete. If the drive is unplugged part way
through a plain copy, you are left with a truncated file that looks complete.

Every file is copied to a `.partial` name, size-checked, renamed into place,
and only then is the staged original deleted. A rename within one volume is
atomic, so a file in your library is either whole or not there at all. Any
`.partial` files left behind by an interrupted run are cleaned up on the next
`deliver`.

### Disc detection does not use mount events

macOS publishes disk events through Disk Arbitration, which looks like the
obvious way to notice a disc. It is not, because encrypted Blu-rays frequently
never present a mountable volume — so the discs you most want to catch would go
unnoticed. `drutil status` reports what the hardware sees whether or not the
disc can be mounted.

### The catalog is safe to share

The watcher and the encoder are separate processes writing to the same SQLite
file, and you will run `status` against it while both are working. Claiming a
job is wrapped in an immediate transaction, so two encoders can never take the
same disc, and the database is opened in write-ahead logging mode so a read
never waits on a write. An existing catalog is switched over the first time it
is opened.

### Only one transcode at a time

HandBrake already saturates every core. Running two encodes in parallel gains
no throughput and doubles the memory, so the queue is deliberately worked one
job at a time.

## Layout

```
src/
  media_server/
    configuration.py     the two roots, and how they are resolved
    job_catalog.py       the SQLite queue and the job states
    makemkv.py           reading discs and decrypting titles off them
    disc_classifier.py   film or show, and what the label says
    rip_worker.py        one disc: scan, rip, record, eject
    disc_watcher.py      the loop that notices a disc and starts a rip
    encode_settings.py   what to ask HandBrake for, and why
    encode_worker.py     one job: transcode into the library shape
    encode_service.py    the loop that drains the queue and delivers
    library_layout.py    where a finished file belongs, Plex-style
    file_names.py        names that survive a filesystem and an SMB share
    disc_drive.py        what is in the drive, and ejecting it
    disc_fingerprint.py  recognising a disc that has been seen before
    library_delivery.py  the crash-safe move to the library drive
    volume_space.py      free space on the disks being written to
    launch_agents.py     the launchd plists and installing them
    service_log.py       service output, without repeating itself
    cli.py               the commands above
  tests/
```

## Running the tests

```sh
cd src
python3 -m unittest discover -s tests -t .
```

No network, no real discs, and no real drives: the drive is stubbed and the
folders are temporary, so the suite runs in well under a second.

## Not built yet

The pipeline above is done and tested. Still to come:

- **Identification** — wire in the existing `movie_lookup.py` and
  `show_lookup.py`, including working out which disc of a split film you just
  put in by comparing the runtime on the disc against the film's known runtime.
  Until that lands, titles come from the disc label and films carry no year,
  so `FELLOWSHIP_EE_D2` arrives in the library as "Fellowship" rather than
  something Plex can match.

Worth repeating: every test here runs against stand-ins for MakeMKV, HandBrake
and the drive. None of it has met a real disc yet.
