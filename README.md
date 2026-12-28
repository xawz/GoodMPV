# GoodMPV

A compact video player for Windows, based on [mpv](https://mpv.io), with a local movie and TV library, anime tracking, configurable controls and a Watch together mode.

## Download

1. Get **GoodMPV-windows.zip** from the [latest release](../../releases/latest).
2. Extract the entire ZIP somewhere like Documents. Wait for extraction to finish, keep all files together, and open **GoodMPV.exe**.

Windows may say "Windows protected your PC" because the app isn't signed. Press "More info", then "Run anyway".

GoodMPV checks for updates and can install them in place. To check manually, go to **Settings > General > Check for updates**.

Your settings, accounts and history stay in the `data` folder next to GoodMPV.exe. Keep that folder when updating or moving your installation; share the original download, not your personal app folder.

## What's new in 1.3.7

This cumulative release includes the changes since 1.2.13.

- **Five native Library layouts:** Classic, Sidebar, Cinema, Control Room and Poster Wall in Settings > Library. They share your local Library and connected account data, with no browser engine. The Library header includes Back, Forward, Home and searchable local/online results; Ctrl+F focuses search.
- **Floating mini-player:** Back to Library keeps the same video playing. Drag or resize the floating 16:9 window; its preferred position and size are remembered. Expand restores playback, Close stops it, and selecting another video expands the existing player while preserving prior progress. Double-click a playing fullscreen video to return directly to the mini-player; double-click in a window enters fullscreen. The explicit fullscreen shortcut and button still toggle fullscreen normally.
- **Motion:** Full, Reduced and Off are selectable. Full uses a shared poster-to-detail reveal and artwork-to-player entrance. Returning from details moves only the selected poster back to its exact original Library card while the rest of the page stays still and fades in together. A temporary in-memory video frame bridges a native size transition; the same decoder and playback clock continue beneath it.
- **Watch lists and progress:** Separate Dropped shelf for TV/anime, On hold and Plan to Watch actions for exact supported titles, and optional catch-up when manually marking an episode watched. Released, unwatched premieres can appear in My List; unannounced or undated placeholders do not count as released episodes. Exact anime MyAnimeList rating links are available when known.
- **Library management:** Rescan & Rename recognizes versioned episode codes and coherent selected series groups. It retains its preview/confirm, conflict protection and local NTFS safeguards.
- **Account requests:** Shared Simkl request pacing and quota handling avoid repeated idle polling. The Console shows an allowance only when returned by the provider, otherwise Unknown, and reports local request/cache counts separately.
- **Playback/window reliability:** Repaired maximized fullscreen placement, black video after fullscreen changes, click-overlap races, incorrect video scaling during mini-player handoffs, and an interface-recreation hang during maximize. The transparent native interface is recreated after the final window placement without replacing the video decoder.

The native mini-player requires the Windows video target and GPU Qt rendering. Unsupported configurations keep the existing stop-and-return behavior. A brief transition frame can be static while playback continues.

See the [1.3.7 release notes](../../releases/tag/v1.3.7) for the full cumulative summary.

## What's new in 1.2.13

- **Rescan & Rename:** Open Settings > Library to identify individual videos or numbered episode groups using exact Simkl results. Preview every proposed filename and matched subtitle file before confirming. New Library setups offer to review clearly unidentified files after the first successful scan. Supported local NTFS renames keep episode numbers and extensions, preserve watch history and playback positions, and offer Undo for the most recent rename in the current session.
- **Ignore and restore:** Exclude individual non-catalog videos without deleting or moving them. Restore ignored files in Settings; replacing an ignored file does not automatically ignore the replacement.
- **On hold:** Put TV shows and anime On hold or Resume them from their detail pages. Find held titles below Plan to watch. Supported account status changes require provider confirmation; unlisted/unmatched titles or unsupported native statuses can use a clearly labeled local-only hold. Movies are unchanged.
- **Exact title matching:** Corrected same-name movie, TV and anime matches so the selected Simkl identity determines category, year, details and artwork across rescans and restarts.
- **Subtitles:** Turn off Forced subtitle font in the subtitle menu to retain author styling when the text subtitle format supplies it.
- **Watch Together:** Retries after connection timeouts, with cancellation available. A filename info button shows the original shared filename when available.
- **Windows fixes:** Recovered the normal cursor after window resizing and fixed intermittent configured console shortcuts when the app is focused, while respecting text fields and shortcut capture.

See the [1.2.13 release notes](../../releases/tag/v1.2.13) for the cumulative update since 1.2.5.

## What's new in 1.2.1

- **Anime4K:** Upscaling presets for anime, automatic quality fallback, configurable shortcuts and remembered preferences for each show. Find the controls in Settings > Video.
- **Subtitles:** Preferred, English, active and external subtitle tracks appear first, with other languages expandable. Supported RAR and 7z subtitle downloads can be opened and synchronization errors are handled without leaving the menu stuck.
- **Library refresh:** The configured folder is checked when GoodMPV starts, with efficient automatic file-change and account updates. The last complete library is retained if its drive is unavailable.
- **SubSource badges:** Left-click to explicitly recheck the exact episode, or middle-click to open its verified SubSource title/season page. Automatic checks remain rate-limited.
- **Search:** All is the default search scope, with fast local matches first and Simkl results alongside them. Choose Library for local-only results. Verified duplicate titles are shown only once.

## What's new in 1.2.0

- **Library:** Search locally as before, or switch to the Simkl catalog to find TV shows, movies and anime online. Open the exact matching title, see genuine ratings and jump to the corresponding Simkl or IMDb page.
- **Arabic subtitles:** My List shows availability for the exact next episode, and unwatched episode rows show their own status. Watched episodes aren't checked.
- **Watch together:** Compatible GoodMPV clients playing the same confirmed media can prepare and coordinate playback starts. Standard Syncplay behavior remains available for older or mixed clients.
- **Controls:** Bind left or right mouse clicks separately from held-button scroll shortcuts, including Play/Pause.
- **Fixes:** Playback and Library layouts adapt as the window shrinks; fullscreen stacking, Back/Forward navigation, filename identification and poster lookup are more reliable.

See [all releases](../../releases) for the full change history.

## Library and online services

- **Search:** The default **All** scope combines local Library matches with the Simkl catalog, with local results first. Choose **Library** to search only your files, and use the separate media type filters to narrow either scope. Simkl catalog searches require a configured client ID; account sign-in is optional for catalog browsing but required for account actions.
- **Ratings:** GoodMPV displays IMDb and Simkl scores only when it has the real rating and an exact title match. If Simkl doesn't provide the IMDb score, you may explicitly enable the optional IMDb ratings fallback for **personal, non-commercial use only**. It downloads roughly 9 MB initially, indexes the data locally and refreshes it weekly when needed. You can turn it off in Settings > Library > Ratings. The dataset is not bundled or shared. [IMDb dataset terms](https://www.imdb.com/interfaces/).
- **Arabic subtitles:** When configured, the app checks SubSource and supported local embedded subtitle metadata for exact episode targets, not whole shows. The SubSource icon is normal for availability, dimmed for confirmed absence, more subdued for unknown/checking and red for errors. Hover for the episode, SubSource and embedded status, and last check time. Known missing next episodes can be checked again hourly while GoodMPV is open. An online listing does not guarantee subtitle compatibility with a particular video release.
- **Watch together:** Coordinated start is designed to reduce timing differences in compatible rooms. Network delay, buffering and different media can still affect synchronization; perfect frame synchronization is not guaranteed.

Information courtesy of IMDb (https://www.imdb.com). Used with permission.

Simkl, IMDb and SubSource marks identify their respective services; no affiliation or endorsement is implied.

## Build it yourself

You need Windows and Python 3.10.

1. `python -m venv .venv`, then `.venv\Scripts\pip install -r requirements.txt`
2. Put `libmpv-2.dll` (mpv v0.42) in a folder named `lib`. Builds are linked on [mpv.io](https://mpv.io/installation/).
3. Run it with `.venv\Scripts\python main.py`, or make the app folder with `build.ps1` from a clean checkout.

## Licence

GoodMPV is free software under the [GNU GPL v3](LICENSE). It uses [mpv](https://github.com/mpv-player/mpv), [python-mpv](https://github.com/jaseg/python-mpv), [Qt for Python](https://doc.qt.io/qtforpython-6/), [NumPy](https://numpy.org) and [webrtcvad](https://github.com/wiseman/py-webrtcvad), each under its own licence. The bundled Anime4K shaders include their [original licence notices](shaders/anime4k/LICENSE.txt). Third-party service data and marks remain subject to their own terms.
