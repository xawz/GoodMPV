GoodMPV
=======

1. Unzip this folder anywhere (for example Documents\GoodMPV). Keep the files together.
2. Double-click GoodMPV.exe.

The first time, a short setup asks for your name, the folder with your movies and
shows, your languages and sound. Simkl, MyAnimeList, SubSource and Syncplay are
optional. Simkl and MyAnimeList have a "How?" button that shows how to get your free ID.
With both connected, anime goes to MyAnimeList, movies and TV shows to Simkl.

Anime4K upscaling controls are in Settings > Video; upscaling and preset modes
can also be chosen with configurable shortcuts. The subtitle menu shows your preferred
language, English and active/external tracks first, with other languages
expandable. Supported RAR and 7z subtitle downloads can be opened.

Library search defaults to All: local matches first, followed by the Simkl
online catalog of TV shows, movies and anime. Choose Library for local-only
results. Online browsing requires a configured Simkl client ID.
Signing in is not required for catalog browsing, but it is for account actions.
The Library checks your folder on startup and keeps account lists current with
rate-limited background checks. Unavailable drives retain the cached Library.

Rescan & Rename (Library) can identify episodes named 1, 01, (1), (01), 0 (1),
S01 (1), S01E01, A (1), A01, E01, Ep 01, Episode 1 and similar supported numbered names.
Obvious consistent sequences wait for identification instead of getting wrong
movie artwork. Numeric or letter-number movie titles remain supported; confirm
that manually selected numbered videos really are episodes before clicking
Rename. Letter-only names with no number require explicit episode assignment
first; GoodMPV never guesses an order from the alphabet. Choose the exact folder, enter the show
title and season, review each original/new filename and confirm. The episode
number and original extension stay unchanged; matching subtitle files keep their
language suffixes. Already named or unrelated files are not renamed. Conflicts
and changed files stop the operation rather than overwriting anything. Safe
batch rename supports local Windows NTFS media and profile folders, one season
folder at a time; network shares and linked folders are not supported.
Undo last rename is available for the last successful rename in the current
session, provided files and original names are still safe to restore.

If an interruption reports a recovery transaction ID, or leaves a
.goodmpv-rename-*.tmp file, stop applications/downloads touching that folder.
Do not manually delete/rename temporary files, attempt another rename, or retry
after restarting GoodMPV. Keep the original files and data/rename-journal intact.
Contact the GoodMPV maintainer with the transaction ID (do not post the private
journal contents publicly). In the matching GoodMPV source on Windows, the
maintainer can explicitly call goodmpv.rename_transaction.recover_rename with
the exact journal directory and transaction ID; it verifies file identities
and refuses unsafe/conflicting recovery. There is no automatic recovery on
startup or a general recovery button in this build. If recovery refuses, keep
the files and journal unchanged for further investigation.

My List's SubSource icon shows Arabic subtitle availability for the exact next
episode and individual unwatched episodes. Hover for SubSource, embedded
subtitle status and last checked time. An online listing does not guarantee
compatibility with your release.
Left-click a SubSource icon to recheck that exact episode; middle-click opens
its verified SubSource title or season page when available.

You can optionally enable the IMDb ratings fallback for personal,
non-commercial use only in Settings > Library > Ratings. It downloads roughly
9 MB initially, stores its index locally and refreshes it when needed.
Terms: https://www.imdb.com/interfaces/
Information courtesy of IMDb (https://www.imdb.com). Used with permission.

Watch together coordinates playback starts with compatible GoodMPV clients on
the same confirmed media. Older or mixed clients use standard Syncplay behavior.
Network and buffering differences may still affect synchronization.

Windows may say "Windows protected your PC" because the app isn't signed:
press "More info", then "Run anyway".

Everything GoodMPV saves (settings, history, pictures) is in the "data" folder here,
so you can move or back up the whole folder. Keep it somewhere you can write to, like
Documents, not Program Files.

To update: GoodMPV tells you when there is a new version (a green "Update" button in the
library, or Settings > General > Check for updates). It only downloads what changed and
keeps your "data" folder. By hand: unzip the new version over this folder and replace the
files, but don't delete "data": that's yours. To start fresh, close GoodMPV and delete "data".

Giving GoodMPV to someone? Give them the original zip, not this folder: "data" has your
history and settings in it.
