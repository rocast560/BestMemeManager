# Using the meme archive app

## Install

You need Python 3.10+ and ffmpeg (`winget install Gyan.FFmpeg`). Double-click `start-archive.bat`. The first run makes a `.venv`, installs PySide6, and puts a "BestMemeManager" shortcut on your Desktop and in the Start menu. Use the shortcut after that.

To have it start with Windows, open Settings (bottom of the sidebar) and tick "Launch at Windows startup". It starts hidden in the tray at login.

The app uses the `downloads/` folder, the same one the Docker downloader saves into, so anything you grab from the web page shows up in the app's Inbox.

## The main window

The sidebar has the library views at the top (Latest, Favorites, Recently sent, Inbox) and your folders under them, each with a count. The grid shows thumbnails that play when you hover over them. Paste an Instagram or TikTok link in the top box and it downloads into Inbox. Photo posts work too: a single photo saves as a .jpg, and a carousel saves every video and photo in it. If a single photo has a song on it (the music you hear in the Instagram app), it saves as an .mp4 instead: the photo held still over the same stretch of the song the post plays. Instagram only sends the song to a signed-in client, so this needs `IG_SESSIONID` or `IG_COOKIES_FILE` set (see [downloader.md](downloader.md)); without it you get the photo on its own. Drag memes onto a folder to move them; use the + next to Folders, or right-click a folder, to make, rename or delete folders.

Latest shows everything, newest first, so whatever you just downloaded or dropped in is the first tile. Folders sort newest first too; switch to "A to Z" at the top right of the grid if you'd rather sort by name.

### Adding your own files

Drag mp4, jpg, png, webp or gif files from Explorer onto the window. The app copies them, so the originals stay where they are.

- Drop on a folder in the sidebar, or anywhere while that folder is open, and they go in that folder.
- Drop anywhere else and they go in Inbox, with a "Put in folder" button next to the confirmation. Its menu lists your folders and can make a new one.
- If a video is still being rendered or downloaded, the app waits for it to finish and then adds it. A copy made halfway through would never play. If nothing has written to the file for 15 seconds and it's still incomplete, you get an error with a Retry button.

Snipmark can send its screen recordings here too. It finds the library through `%APPDATA%\reelgrab\connect.json`, which the app writes each time it starts.

## Cutting a clip out of a video

Paste a YouTube link in the top box. The video downloads in up to 1080p into a YouTube folder, and the editor opens on it when it's done (if you've switched to another app by then, it waits behind an "Edit clip" button instead). A link with a time in it (`?t=79`) opens at that moment. To edit any other video, select it and press E, or right-click it and pick "Edit clip".

1. Drag the two purple handles around the part you want, or play the video and press I where it starts and O where it ends. You can also type the times. Scroll on the timeline to zoom in, Shift+scroll to move along it.
2. To join several moments, go to the next one and press "Add piece". Pieces play in the order you added them.
3. "Preview clip" plays what you'll get.
4. "Save and copy" makes the new clip, shrinks it under the Discord limit if it has to, and copies it. Paste it in Discord with Ctrl+V. "Save" does the same without copying.

The new clip goes in the same folder as the video, or in Inbox if the video came from YouTube. The video itself is never changed. Playlists and live streams that are still running can't be downloaded.

Videos over 3 minutes don't get a shrunk copy ahead of time, since they're mostly there to be cut. Copying one anyway starts making it.

| Key (in the editor) | Does |
|---|---|
| Space | play / pause |
| I, O | start / end the piece at the playhead |
| P | preview the finished clip |
| A | add a piece |
| Left, Right | 1 second back / forward (Shift: 5 seconds) |
| , and . | one frame back / forward |
| M | sound on / off in the saved clip |
| Ctrl+Enter | save and copy |
| Ctrl+S | save |

If every YouTube link starts failing, YouTube changed something and yt-dlp needs an update: `.venv\Scripts\python -m pip install -U "yt-dlp[default]"`, then restart the app. It also needs Node.js or Deno installed.

## Getting a clip into Discord

- Select it and press Ctrl+C, then Ctrl+V in Discord. The app puts the file itself on the clipboard, same as copying it in Explorer.
- Drag the tile straight into Discord. Dropping it on your desktop makes a copy, and the archive keeps its file.
- Press Ctrl+Shift+M from anywhere. A search box pops up, you type a few letters, press Enter, and the clip gets pasted into whatever window you were in. Shift+Enter copies without pasting.
- Left-click the tray icon (by the clock and wifi) for a smaller panel with search, Latest / Favorites / Sent / Folder tabs, and a link box. Click a clip to copy it. Right-click it to favorite, tag, move or delete it. Double-clicking the tray icon opens the full window.

Closing the main window doesn't quit the app, so the hotkey and tray panel keep working. Quit from the tray menu.

Every clip gets converted to H.264 video with AAC audio so it plays on phones (Instagram's VP9 and TikTok's H.265 don't play on iPhones). Discord caps free uploads at 10 MB, so anything bigger gets a shrunk copy, and that copy is what Discord receives. Your original stays as it was, and the copy keeps the clip's name. Pictures are never converted or shrunk; they go to Discord as they are.

## Keys

| Key (in the grid) | Does |
|---|---|
| Ctrl+C | copy for Discord |
| F | favorite / unfavorite |
| T | edit tags |
| F2 | rename |
| Del | move to trash |
| Ctrl+Z | undo the last move, rename or delete |
| E | cut a clip out of it |
| Enter | open in your video player (or photo viewer) |
| Ctrl+F | search |
| Ctrl+L | jump to the link box |

## Where things are kept

Deleted clips go to `downloads/.reelgrab/trash`, and Ctrl+Z brings them back with their tags. Tags and favorites live in a small SQLite file in `downloads/.reelgrab/`, next to the thumbnails and the shrunk copies. If you rename or move clips in Explorer while the app is running, it notices within a couple of seconds and keeps their tags.

Settings (bottom of the sidebar): the hotkey, the size limit (raise it if you have Nitro), whether Enter in the picker pastes or only copies, the archive folder, launch at startup, and a button to recreate the shortcuts. They're saved in `%APPDATA%\reelgrab\settings.json`, and `REELGRAB_ARCHIVE_DIR` overrides the folder.

## Checking it by hand

A few things can't be tested automatically, so check them after changing the send code:

1. Ctrl+C a clip, Ctrl+V in Discord, and it uploads.
2. Dragging a tile into Discord uploads it, and dragging one to the desktop leaves the archive's file where it was.
3. Ctrl+Shift+M in Discord, type, Enter, and the clip is in the message box.
4. A clip over 10 MB arrives under 10 MB and plays in the Discord phone app.
5. With the main window closed, the hotkey still opens the picker.
