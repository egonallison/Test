# Music Practice

A small app for practising one or more instruments (it started as a cello app):

- **MuseScore files** in a folder on your computer: browse, search, open them in
  MuseScore with one click, or **play along** inside the app. It remembers which
  pieces you practised and when.

  **Play along** shows the sheet music and plays it, with the current measure
  highlighted and the page scrolling to follow. You can:
  - slow it down (40–120 %) without changing the pitch
  - turn on a one-bar **count-in**
  - mute your own part and **hear only the accompaniment** (or hear a single part)
  - click any measure to start from there
  - **loop** a range of measures
  - press the space bar to play and pause

  MuseScore itself makes the audio and page images. The first time you open a piece,
  this takes a few seconds to a minute, and after that it's cached.
- **Local videos and backing tracks** in a folder on your computer (by default
  `~/Videos/Cello Backtrack`): `.mp4`, `.webm`, `.mov`, `.mkv`, `.mp3`, `.m4a`,
  `.wav`, `.ogg` and `.flac`. Subfolders show up as groups. It **remembers where you stopped in
  each video**, and which one you played last, and picks up from there. Videos you
  finished get a ✓. You also get speed (slower without changing pitch), ±5 s, an A–B
  loop, and "play the next one when it ends". Formats browsers can't play (such as `.avi`
  and `.wmv`) are listed with a button to open them in your usual video player.

  **My playlists**: make your own playlists of local videos, for example a warm-up routine
  or the pieces for a recital. Add videos with the **+** next to each one (or with "Add to
  playlist" while a video is open), change the order with ↑ ↓, and remove with ✕. A playlist
  plays its videos in order, and remembers which one you're on and where in it you stopped.
  Playlists remember each video's full location, so they keep working when you change
  the videos folder, and one playlist can mix videos from different folders.
- **YouTube playlists**: add any playlist link. The app saves **which video you were
  on and where in that video**, every few seconds and whenever you pause, switch
  playlists or close the page. Next time it picks up from that spot. If videos were
  added to or removed from the playlist since then, it finds your video by its ID.
  There are also practice controls: speed (0.5× to 1.25×), ±5 s, and an **A–B loop**
  for drilling a passage.

- **Several instruments.** Pick the instrument at the top, or choose "+ Add instrument…".
  Each instrument has its own scores folder, videos folder, YouTube playlists, local
  playlists, saved positions and practice log. Your original setup became **Cello**, and a
  copy of the old settings file is kept as `~/.cello-practice/state.before-instruments.json`.
- **Practice log.** Practice time is counted per instrument, automatically, while a score,
  video or YouTube video plays. Use the **timer** at the top for practice without the app,
  or add time on the **Practice log** tab. That tab shows today, the last 7 and 30 days,
  your streak (days in a row with at least a minute), a chart of the last 4 weeks (also
  available as a table), and all your instruments side by side.

## Requirements

- Python 3.9 or newer (already installed on macOS and most Linux systems).
  Nothing else to install.
- [MuseScore](https://musescore.org) (optional, but recommended). It's needed to open
  `.mscz` files and for play-along and previews. The app looks for every MuseScore
  installed (on the PATH, Flatpak, Snap, AppImages in `~/Applications`, `~/Downloads`,
  `~/bin` and so on) and uses the **newest** one. The terminal shows which one it chose.
  To pick a specific one, start the app once with
  `--musescore /path/to/MuseScore-Studio-4.x.AppImage`. It's remembered; pass
  `--musescore ""` to go back to automatic.

## Run it

```bash
python3 cello_practice.py --scores ~/Documents/MuseScore4/Scores
```

Your browser opens at <http://localhost:8765>. The scores folder is remembered,
so after the first time you can start it with just:

```bash
python3 cello_practice.py
```

You can also change the folder in the app with the **Change** button. Subfolders
are included, and they show up as groups (for example "Suzuki Book 2").

Choose another videos folder with `--videos /path/to/folder`, or with **Change** on the
Videos tab.

**Change…** opens your computer's own folder window (on Linux this needs `zenity`
on GNOME or `kdialog` on KDE; on Mac and Windows nothing extra is needed). The window
can open behind the browser. If no folder window is available, the app shows its own
folder browser instead.

Options: `--port 9000` and `--no-browser`.

## Supported score files

`.mscz`, `.mscx`, `.musicxml`, `.mxl`, `.xml`, `.pdf`. PDFs preview directly in the app.
The other formats are converted to PDF for preview by MuseScore, and the result is cached.

## Where your progress is saved

`~/.cello-practice/state.json` (playlist positions, scores folder, practice history).
Set `CELLO_PRACTICE_HOME` to keep it somewhere else, for example a synced folder
so that two computers share it.

## Tests

```bash
python3 -m unittest discover -s tests
```
