# MP3 Downloader for Mac

A simple Mac app for saving YouTube videos, playlists and **whole channels** as MP3 files.
Paste a link, press **Download MP3s**, and watch the progress.

Works on Intel and Apple Silicon Macs (macOS 10.15 Catalina or newer).
No Homebrew, no developer tools and no admin password needed.

## Install

1. Open **Terminal** (press `Cmd + Space`, type `Terminal`, press Return).
2. Paste this line and press Return:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/1azza/mac-mp3-downloader/main/install.sh | bash
   ```

3. Wait a minute or two. The app opens by itself when it's done.
   Afterwards, open it any time from Launchpad or Spotlight: **MP3 Downloader**.

If anything ever stops working, just run the same line again: it repairs and updates everything.

## Using it

| | |
|---|---|
| **Link** | A video, a playlist, or a channel (e.g. `https://www.youtube.com/@SomeChannel`). Several links separated by spaces also work. |
| **Save MP3s in** | Defaults to `Music/MP3 Downloader`. Each playlist or channel gets its own folder. |
| **Quality** | "Best" is roughly 245 kbps; 320 kbps, 192 kbps and 128 kbps are also offered. |
| **Skip videos already downloaded** | Re-run a channel later and only new videos are fetched. Stopping and restarting is safe. |
| **Add cover art** | Puts the video thumbnail (cropped square) into the MP3, with title, artist and album. |
| **Channels: also get Shorts and past live streams** | Off by default, so a channel link gets just its normal videos. |
| **Use browser login** | Only if YouTube says *"Sign in to confirm you're not a bot"*: pick the browser you're signed into YouTube with. |
| **Update yt-dlp** | YouTube changes often. The app updates itself automatically twice a day; this button does it now. |

## What gets installed

Everything lives inside `/Applications/MP3 Downloader.app` (or `~/Applications` if `/Applications` isn't writable):

- a private copy of Python ([python-build-standalone](https://github.com/astral-sh/python-build-standalone))
- [yt-dlp](https://github.com/yt-dlp/yt-dlp), the downloader
- [ffmpeg](https://ffmpeg.org) ([static builds](https://github.com/eugeneware/ffmpeg-static)), to convert to MP3
- [deno](https://deno.com), which yt-dlp uses to read YouTube pages

Nothing else on the Mac is changed. Settings are kept in `~/Library/Application Support/MP3 Downloader`,
and a log in `~/Library/Logs/MP3 Downloader.log`.

## Uninstall

Drag **MP3 Downloader** from Applications to the Bin. Optionally also delete
`~/Library/Application Support/MP3 Downloader`.

## Troubleshooting

- **"Sign in to confirm you're not a bot"**: set *Use browser login* to your browser and try again.
  For Chrome, macOS will ask for your login password once to let the app read its cookies.
- **"Too many requests"**: YouTube is rate-limiting. Wait an hour and press Download again;
  files you already have are skipped.
- **Something else**: press *Update yt-dlp*, try again, then re-run the install line.

Only download content you have the right to download.
