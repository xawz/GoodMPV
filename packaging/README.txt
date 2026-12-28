GoodMPV
=======

1. Extract the entire ZIP anywhere (for example Documents\GoodMPV). Wait for extraction to finish and keep all files together.
2. Double-click GoodMPV.exe.

The first time, a short setup asks for your name, the folder with your movies and
shows, your languages and sound. Simkl, MyAnimeList, SubSource and Syncplay are
optional. Simkl and MyAnimeList have a "How?" button that shows how to get your free ID.
With both connected, anime goes to MyAnimeList, movies and TV shows to Simkl.

Anime4K upscaling controls are in Settings > Video; upscaling and preset modes
can also be chosen with configurable shortcuts. The subtitle menu shows your preferred
language, English and active/external tracks first, with other languages
expandable. Supported RAR and 7z subtitle downloads can be opened.
Turn off Forced subtitle font in the subtitle menu to use the translator's
original styling on text tracks that provide their own style.

Library search defaults to All: local matches first, followed by the Simkl
online catalog of TV shows, movies and anime. Choose Library for local-only
results. Online browsing requires a configured Simkl client ID.
Signing in is not required for catalog browsing, but it is for account actions.
The Library checks your folder on startup and refreshes Simkl on activity rather
than repeatedly polling while idle. Unavailable drives retain the cached Library.
The Console reports Simkl's allowance only when the service actually returns it;
Unknown means it has not provided a current allowance. Local request/cache counts
are separate. Queued writes wait safely when a provider is rate-limiting them.

In Settings > Library > Layout, choose Classic, Sidebar, Cinema, Control Room or
Poster Wall. Classic is the original Library; each of the others uses the same
local library and account data. Dropped TV shows and anime appear in a separate
list, not the current My List or On hold queue. Their saved files and progress
are retained. Layouts do not send account-status changes.
The Library header has real Back, Forward and Home buttons and a search field.
Ctrl+F focuses search; Escape clears it. The Layout chooser remains in Settings.
Plan to Watch changes an exact supported title's connected provider list status
only after you choose it; completed/watched movies and uncertain matches are
not silently reset. Existing watch history and local files are preserved.

Choose Full, Reduced or Off motion in Settings > Library. Full uses the slower
Shared element poster-to-detail and first-play entrance. Returning from details
moves only the selected poster to its original Library card; the rest stays
stationary and fades in together. The mini handoff keeps its separate faster
timing. Full follows Windows'
reduced-animation preference when system animations are disabled. While a video
is playing, Back to Library keeps playback in a floating mini-player. Drag its
picture or title area to position it and drag an edge or corner to resize it;
hover or focus the mini-player to see its controls and resize affordances;
the mini-player stays within the window and saves its size and location. Its
Expand button restores the full player at the same position; Close stops the
video. Selecting another video while the mini-player is active expands that
same player into the main view and preserves the previous viewing progress.
Double-click a playing fullscreen video to return directly to the Library
mini-player; double-click the video in a window to enter fullscreen. The
explicit fullscreen shortcut and button still toggle fullscreen normally.
The mini-player uses the existing video decoder, not a second player. While
the native video region changes size, an in-memory frame briefly bridges the
transition so the renderer cannot show a clipped or misplaced picture; the
decoder and playback continue beneath it. The frame is not saved to disk.
The floating video requires the native Windows video target and GPU Qt rendering;
without them, Back to Library retains the normal stop-and-return behavior.

In Settings > Library, open Rescan & Rename to review unidentified videos or
browse a local folder. Numbered episode groups appear first; individual videos
can also be selected. Search Simkl and choose the exact TV show, anime or movie.
For an episode, confirm the season and episode number; a reliable existing
number is retained, and letter-only names need an explicit episode assignment.
No order is guessed from letters. New Library setups offer a one-time review
of clearly unidentified videos after the first successful scan; other files
can be selected manually in Settings.

Preview all proposed names and their matched subtitle sidecars, then confirm
before anything is renamed. Original extensions and matching subtitle suffixes
are kept. Watch history and saved playback positions follow renamed videos.
Conflicts and changed files stop the operation instead of overwriting anything.
Safe rename is supported for ordinary files in configured local Windows NTFS
folders, with bounded batches. Network shares and linked folders are not
supported. Undo last rename restores the last successful rename in the current
session when the files and original names are still safe to restore.
Ignore an individual non-catalog video to exclude it without moving or deleting
the file. Restore it in Settings. A replacement file is not ignored automatically.

TV shows and anime can be put On hold and resumed from their detail pages.
On hold appears below Plan to watch. Supported Simkl and MyAnimeList list
status changes require provider confirmation. Unlisted/unmatched titles or
unsupported native statuses can use a clearly labeled local-only hold. Movies
remain unchanged; existing watch progress and local files are retained.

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
Watch Together retries after a connection timeout; Leave/Cancel stops retrying.
The info button next to a video title shows its original filename when available
and shared; private or unavailable filenames are not exposed.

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
