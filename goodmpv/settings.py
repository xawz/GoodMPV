"""GoodMPV settings: the schema shown in the Settings window, a JSON store,
and the code that applies each value to mpv while it plays (no relaunch).

Every change applies the moment you make it. Cancel puts back the values
from when the window opened; Apply / Done write them to disk.
"""
from __future__ import annotations

import copy
import json
import os
import math

from PySide6.QtCore import Property, QObject, QStandardPaths, QUrl, Signal, Slot

from . import secret
from PySide6.QtGui import QDesktopServices, QFontDatabase

from .player import lang_codes
from .version import VERSION

AUDL = ["Japanese", "English", "Original language", "Arabic", "Spanish", "French", "German", "Korean", "Chinese"]
SUBL = ["English", "Off", "Arabic", "Spanish", "French", "German", "Japanese", "Korean", "Chinese"]
LIBRARY_LAYOUTS = ("simkl", "sidebar", "cinematic", "dashboard", "gallery")
LIBRARY_LAYOUT_LABELS = ("Simkl original", "Sidebar", "Cinema stage", "Control Room", "Poster Wall")
LIBRARY_MOTIONS = ("full", "reduced", "off")


def _library_ui_value(key, value):
    """Validate persistent display-only preferences; never apply bad geometry."""
    if key == "libraryLayout":
        return value if isinstance(value, str) and value in LIBRARY_LAYOUTS else "simkl"
    if key == "libraryMotion":
        return value if isinstance(value, str) and value in LIBRARY_MOTIONS else "full"
    if key == "librarySidebarCollapsed":
        return value if type(value) is bool else False
    if key in ("miniWidth", "miniX", "miniY"):
        default = 360 if key == "miniWidth" else 1.0
        lo, hi = (240, 840) if key == "miniWidth" else (0.0, 1.0)
        return value if type(value) in (int, float) and lo <= value <= hi and math.isfinite(value) else default
    return value


def _system_reduced_motion():
    if os.name != "nt":
        return False
    try:
        import ctypes
        enabled = ctypes.c_int(1)
        # SPI_GETCLIENTAREAANIMATION; read the user's Windows preference once.
        return bool(ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)) and not bool(enabled.value)
    except (AttributeError, OSError):
        return False


HWDEC = {
    "Auto (recommended)": "auto-safe", "NVIDIA (NVDEC)": "nvdec", "Direct3D 11 (D3D11VA)": "d3d11va",
    "Vulkan": "vulkan", "Copy mode (most compatible)": "auto-copy", "Off (CPU only)": "no",
}
# names used before 2026-12-13 -> today's choices
_HWDEC_OLD = {
    "Auto — safe (recommended)": "Auto (recommended)", "Auto — any method": "Auto (recommended)",
    "Auto — copy mode": "Copy mode (most compatible)", "D3D11VA": "Direct3D 11 (D3D11VA)",
    "D3D11VA — copy": "Copy mode (most compatible)", "DXVA2": "Direct3D 11 (D3D11VA)",
    "DXVA2 — copy": "Copy mode (most compatible)", "NVDEC (NVIDIA)": "Auto (recommended)",
    "NVDEC — copy (NVIDIA)": "Copy mode (most compatible)", "CUDA (NVIDIA)": "NVIDIA (NVDEC)",
    "CUDA — copy (NVIDIA)": "Copy mode (most compatible)", "Vulkan — copy": "Copy mode (most compatible)",
}


def hwdec_for(choice, api):
    """The hwdec value for mpv. Each method works with one graphics API only (measured: D3D11VA
    with Vulkan, or NVDEC with Direct3D 11, silently fall back to the CPU), so a mismatch uses
    that method's copy version. Then ',auto-safe': a file the method can't decode (VC-1 with
    Vulkan) uses the best other hardware way instead of the CPU."""
    hw = HWDEC.get(choice, "auto-safe")
    if hw in ("auto-safe", "auto-copy", "no"):
        return hw
    fits = {"nvdec", "vulkan"} if api == "Vulkan" else {"d3d11va"}
    return (hw if hw in fits else hw + "-copy") + ",auto-safe"
LIBZOOM = ["50%", "67%", "75%", "80%", "90%", "100%", "110%", "125%", "150%", "175%", "200%"]
ACCENTS = ["#F59A23", "#4DA3FF", "#E5484D", "#3DD68C", "#B48CFF"]

# The original Anime4K preference names and saved per-show identity are stable.
_A4K_CHOICES = {
    "a4k": ("Off", ("Off", "Anime only", "Always")),
    "a4kMode": ("Automatic", ("Automatic", "A", "B", "C", "A+A", "B+B", "C+A")),
    "a4kQ": ("High", ("Fast", "High")),
}
_A4K_ACTIONS = frozenset(("kAnime4K", "kAnime4KMode", "kA4k_A", "kA4k_B", "kA4k_C",
                          "kA4k_AA", "kA4k_BB", "kA4k_CA"))


def _a4k_value(key, value):
    if key in _A4K_CHOICES:
        default, choices = _A4K_CHOICES[key]
        return value if isinstance(value, str) and value in choices else default
    if key != "a4kShows":
        return value
    if not isinstance(value, dict):
        return {}
    clean = {}
    for show, entry in value.items():
        if not isinstance(show, str) or not show.strip() or not isinstance(entry, dict):
            continue
        # Keep valid old entries and future fields; only remove malformed known
        # fields that would otherwise force filters or invalid shader presets.
        entry = dict(entry)
        if "on" in entry and type(entry["on"]) is not bool:
            entry.pop("on")
        if "mode" in entry and (not isinstance(entry["mode"], str) or entry["mode"] not in _A4K_CHOICES["a4kMode"][1]):
            entry.pop("mode")
        if entry:
            clean[show] = entry
    return clean


def _valid_shortcut_list(value):
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def _G(title, rows, note=""):
    return {"title": title, "note": note, "rows": [
        dict(zip(("key", "type", "label", "help", "default", "opts"), r + ([None] if len(r) == 5 else []))) for r in rows]}


def screen_key(scr):
    """Stable id of a monitor: its name plus serial number (not its position, which changes)."""
    return f"{scr.name()}|{scr.serialNumber()}"


def screen_label(scr):
    g = scr.geometry()
    hz = round(scr.refreshRate())
    return f"{scr.name() or 'Monitor'} — {g.width()}×{g.height()}" + (f" {hz} Hz" if hz else "")


def schema():
    pics = QStandardPaths.writableLocation(QStandardPaths.PicturesLocation)
    return [
        {"id": "general", "label": "General", "icon": "M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6", "groups": [
            _G("Window", [
                ["onTop", "select", "Keep window on top", "Keeps the player above other windows. “While playing” lets other windows cover it when you pause.", "Never", ["Never", "While playing", "Always"]],
                ["monitor", "monitor", "Open on monitor", "Which screen GoodMPV opens on. “Where it was closed” reopens on the monitor you last used it on.", "last"],
                ["winSize", "select", "Window size", "How big the window is when the player opens a video.", "Remember last size", ["Remember last size", "Fit the video", "50% of screen", "75% of screen"]],
                ["startFull", "toggle", "Start in fullscreen", "Every video opens straight into fullscreen.", False],
                ["playbackCloseAction", "select", "Playback close button", "What the X in playback does. Choose Ask each time to show the choice again.", "Ask each time", ["Ask each time", "Close GoodMPV", "Back to Library"]],
            ]),
            _G("Screenshots", [
                ["shotFmt", "seg", "Format", "PNG keeps full quality. JPG and WebP make much smaller files.", "PNG", ["PNG", "JPG", "WebP"]],
                ["shotDir", "path", "Save to", "The folder screenshots are saved in.", os.path.join(pics, "Screenshots")],
                ["shotSubs", "toggle", "Include subtitles", "Screenshots include the subtitles that are on screen at that moment.", True],
            ]),
            _G("Updates", [
                ["autoUpdate", "toggle", "Look for updates automatically", "Checks for a new GoodMPV when it starts and every few hours. You decide when to install it.", True],
                ["update", "action", "GoodMPV " + VERSION, "Looks for a new version now.", "", "Check for updates"],
                ["whatsNew", "action", "What’s new", "What changed in this version and the ones before.", "", "Show"],
            ]),
        ]},
        {"id": "playback", "label": "Playback", "icon": "M12 2a10 10 0 100 20 10 10 0 000-20zM10 8l6 4-6 4z", "groups": [
            _G("Resume", [
                ["resume", "toggle", "Resume where I left off", "Reopening a video continues from where you stopped watching.", True],
            ]),
            _G("Playlist", [
                ["autoNext", "toggle", "Play next file automatically", "When a video ends, the next one in the folder starts. Handy for watching a series.", True],
                ["loop", "seg", "Loop", "Repeat the current video, or the whole folder, when it ends.", "Off", ["Off", "File", "Playlist"]],
                ["endAction", "select", "When everything has finished", "What happens after the last video ends.", "Stay on last frame", ["Stay on last frame", "Close the player"]],
            ]),
            _G("Seeking and speed", [
                ["seekStep", "seg", "Skip buttons jump", "How far the back and forward buttons jump. The ← and → keys use the same step.", "10 s", ["5 s", "10 s", "30 s"]],
                ["exact", "toggle", "Precise seeking", "Jumps land on the exact moment instead of the nearest keyframe. Slightly slower on very large files.", True],
                ["pauseMin", "toggle", "Pause when minimised", "Playback pauses when you minimise the window, and resumes when you bring it back.", False],
            ]),
        ]},
        {"id": "video", "label": "Video", "icon": "M3 4h18v12H3zM8 20h8M12 16v4", "groups": [
            _G("Decoding", [
                ["hwdec", "select", "Hardware decoding", "Lets the graphics card decode video instead of the CPU: cooler, quieter, and smooth for 4K and HEVC. Auto picks the best way for your card and the Graphics API below (NVDEC on NVIDIA with Vulkan, D3D11VA with Direct3D 11) and works on NVIDIA, AMD and Intel. Copy mode sends each frame back through the CPU: a little slower, but works everywhere. The Info panel shows which way a video is really using.", "Auto (recommended)", list(HWDEC)],
                ["gpuApi", "select", "Graphics API", "How mpv draws on your graphics card. Vulkan suits NVIDIA and recent AMD cards; Direct3D 11 is the most widely supported on Windows. Auto lets mpv choose (Direct3D 11).", "Vulkan", ["Vulkan", "Direct3D 11", "Auto"]],
            ], "GoodMPV draws video with mpv’s own gpu-next renderer, like mpv.net, so Dolby Vision colours and HDR are handled correctly."),
            _G("Picture quality", [
                ["scale", "seg", "Scaling quality", "How carefully the picture is resized to your screen. Standard is mpv’s own default and looks great on most PCs. High quality is sharper but needs a stronger graphics card. Fast is for weak laptops.", "High quality", ["Fast", "Standard", "High quality"]],
                ["deband", "toggle", "Remove banding", "Smooths the visible steps in gradients, like skies and dark scenes.", True],
                ["interp", "toggle", "Smooth motion", "Blends frames so 24 fps films pan smoothly on 60 Hz screens, without the “soap opera” look. Times video to your screen’s refresh, which needs a lot of GPU on 144 Hz+ screens with High quality scaling. mpv.net doesn’t do this unless video-sync is set too.", False],
                ["deint", "select", "Deinterlacing", "Removes the comb-like lines in old TV recordings. Auto only acts on interlaced video.", "Off", ["Auto", "Always", "Off"]],
            ]),
            _G("Anime upscaling (Anime4K)", [
                ["a4k", "select", "Anime upscaling", "Sharpens anime and cleans up its lines when the picture is shown bigger than the video, like a 720p or 1080p episode on a 1440p or 4K screen. Anime only uses it for shows and films GoodMPV knows are anime. It switches itself off when the video already fills the window, and if your PC can’t keep up. It makes live action look painted. What you choose with the shortcuts is remembered for that show.", "Off", ["Off", "Anime only", "Always"]],
                ["a4kMode", "select", "Upscaling mode", "Anime4K’s modes, each for a different kind of video. A: sharp, for most 1080p anime. B: softer, for 720p and anime with ringing around lines. C: cleans noise, for 480p and old DVDs. A+A, B+B and C+A add a second pass for very blurry or old video, and need more from the graphics card. Automatic picks A, B or C from the video’s resolution.", "Automatic", ["Automatic", "A", "B", "C", "A+A", "B+B", "C+A"]],
                ["a4kQ", "seg", "Upscaling quality", "High is Anime4K’s best, for strong graphics cards (about a GTX 1080 / RTX 2060 or better). Fast is for weaker cards and laptops. If High drops frames, GoodMPV uses Fast by itself.", "High", ["Fast", "High"]],
            ], "Shortcuts for the video you’re watching (change them in Settings → Shortcuts): Ctrl+1 to Ctrl+6 pick a mode, Ctrl+A turns it on or off, Ctrl+Shift+A tries the next mode. Anime4K by bloc97."),
            _G("HDR and Dolby Vision", [
                ["dovi", "toggle", "Use Dolby Vision colours", "Reads the Dolby Vision data inside the file so colours come out right, on an SDR screen too. This is what stops Dolby Vision videos looking purple or green.", True],
                ["tonemap", "select", "HDR tone mapping", "How HDR and Dolby Vision brightness is fitted to a normal (SDR) screen. Auto picks the best method for each video.", "BT.2390", ["Auto", "BT.2390", "Hable", "Reinhard"]],
                ["peak", "slider", "Display peak brightness", "Only used when Windows HDR is on: your screen’s brightest level, used to fit HDR highlights. You’ll find it in your monitor’s specifications.", 400, {"min": 200, "max": 1600, "step": 50, "unit": " nits"}],
                ["hdrPass", "toggle", "Send HDR to display", "If Windows HDR is on, sends HDR straight to your screen instead of converting it.", False],
            ]),
        ]},
        {"id": "audio", "label": "Audio", "icon": "M11 5L6 9H2v6h4l5 4zM15.5 8.5a5 5 0 010 7M19 5a10 10 0 010 14", "groups": [
            _G("Output", [
                ["device", "device", "Audio device", "Where the sound plays. The list shows the audio devices found on your PC. Autoselect follows the one chosen in Windows.", "auto"],
                ["channels", "select", "Speaker setup", "Match your speakers. Surround tracks are mixed down if you have fewer speakers.", "Auto", ["Auto", "Stereo", "5.1", "7.1"]],
                ["exclusive", "toggle", "Exclusive mode", "Takes full control of the audio device for bit-perfect sound. Other apps go silent while the player is open.", False],
                ["passthrough", "toggle", "Send surround to receiver", "Sends Dolby and DTS audio untouched to an AV receiver over HDMI or optical. Turn on only if you have one.", False],
            ]),
            _G("Volume", [
                ["vol", "slider", "Starting volume", "The volume every video starts at, unless “Remember volume” is on.", 70, {"min": 0, "max": 100, "step": 5, "unit": "%"}],
                ["remVol", "toggle", "Remember volume", "Keeps the volume you last used, between videos and after closing the player.", True],
                ["volMax", "select", "Maximum volume", "Lets you boost quiet videos above 100%. Very loud scenes may distort.", "130%", ["100%", "130%", "150%", "200%"]],
            ]),
            _G("Language", [
                ["audAnime", "select", "Anime", "The audio language every anime starts in. If a file doesn’t have it, the original language plays. Files in a folder with “anime” in its name count as anime.", "Japanese", AUDL],
                ["audOther", "select", "Movies and TV shows", "The audio language for everything that isn’t anime. If a file doesn’t have it, the original language plays.", "English", AUDL],
                ["audRemember", "toggle", "Remember my choice per show", "Switch the audio once during an episode and the rest of that show or anime keeps it. No need to change it again next episode.", True],
                ["audSaved", "action", "Shows with their own choice", "See the shows where you picked a different audio language, and clear any you like.", "", "Manage…"],
            ]),
        ]},
        {"id": "subs", "label": "Subtitles", "icon": "M3 5h18v14H3zM7 13h4M13 13h4M7 16h10", "groups": [
            _G("Language", [
                ["subLang", "select", "Subtitle language", "The subtitle language for everything: movies, TV shows and anime. Choose Off to start without subtitles.", "Arabic", SUBL],
                ["subRemember", "toggle", "Remember my choice per show", "Change or turn off subtitles once during an episode and the rest of that show or anime keeps your choice.", True],
                ["subSaved", "action", "Shows with their own choice", "See the shows where you picked different subtitles, and clear any you like.", "", "Manage…"],
            ]),
            _G("Files", [
                ["extLoad", "select", "Load subtitle files next to the video", "Picks up .srt and .ass files in the same folder. “Similar names” also matches files like Movie.en.srt.", "Similar names", ["Similar names", "Exact name only", "Off"]],
            ]),
            _G("SubSource", [
                ["ssAuto", "toggle", "Get subtitles automatically", "When a file has no subtitles in your language, the player finds them on SubSource and loads the best match. Your languages come from “Language” above.", True],
                ["ssSkip", "toggle", "Skip files that already have my language", "Doesn’t search when the file already has built-in or side-by-side subtitles in your language.", True],
                ["ssSync", "select", "Sync timing", "Lines subtitles up with the video. “Automatic” matches them to the built-in subtitles when the file has any (fast), otherwise to the speech in the audio.", "Automatic", ["Automatic", "To the audio", "To built-in subtitles", "Off"]],
                ["ssHI", "toggle", "Prefer hearing-impaired subtitles", "Picks subtitles that also describe sounds, like [door slams], when there’s a choice.", False],
                ["ssSave", "toggle", "Save subtitles next to the video", "Keeps the downloaded, synced file beside the video, so it loads instantly next time and works in other players.", True],
            ]),
            _G("Look", [
                ["forceSubStyle", "toggle", "Forced subtitle font", "Use your Look settings instead of the subtitle file's own font and styling. Turn off to keep translator styling when present.", True],
                ["font", "font", "Font", "The typeface used for all text subtitles when forced, or as a fallback for plain text.", "Segoe UI"],
                ["subSize", "slider", "Size", "How big subtitles are. The size buttons in the subtitle menu change this too.", 60, {"min": 50, "max": 200, "step": 5, "unit": "%"}],
                ["subColor", "swatch", "Text colour", "The colour of all text subtitles when forced, or as a fallback for plain text.", "#FFFFFF", ["#FFFFFF", "#FFE45C", "#9EE7FF", "#C7F59A"]],
                ["outline", "slider", "Outline thickness", "A dark outline keeps text readable on bright scenes.", 2, {"min": 0, "max": 6, "step": 0.5, "unit": " px"}],
                ["shadow", "toggle", "Drop shadow", "Adds a soft shadow under the text.", True],
                ["subPos", "slider", "Distance from bottom", "How high subtitles sit above the bottom edge of the picture.", 4, {"min": 0, "max": 20, "step": 1, "unit": "%"}],
            ], "With Forced subtitle font on, your Look settings apply to all text subtitles, including ASS/SSA. When off, source styles and supported inline formatting are preserved. Plain text still uses your Look settings. Image subtitles such as PGS/VobSub and subtitles burned into the picture cannot be restyled."),
            _G("Timing", [
                ["delayStep", "seg", "Delay step", "How much each − / + press in the subtitle and audio menus moves the timing.", "0.1 s", ["0.05 s", "0.1 s", "0.25 s"]],
            ]),
        ]},
        {"id": "interface", "label": "Interface", "icon": "M3 3h18v18H3zM3 9h18M9 21V9", "groups": [
            _G("Look", [
                ["accent", "swatch", "Accent colour", "The colour of the seek bar, switches and highlights.", "#F59A23", ACCENTS],
                ["barSize", "seg", "Control bar size", "Compact is the size you see now. Larger sizes are easier to use on a TV.", "Compact", ["Compact", "Normal", "Large"]],
                ["libZoom", "select", "Library zoom", "How big the library is drawn, like zoom in a web browser: smaller fits more posters on screen. Ctrl and + / − or Ctrl and the mouse wheel change it too; Ctrl+0 puts it back to 100%.", "100%", LIBZOOM],
                ["setZoom", "select", "Settings zoom", "How big this Settings window is drawn. The same keys work while Settings is open.", "100%", LIBZOOM],
            ]),
            _G("Controls", [
                ["hideDelay", "select", "Hide controls after", "Controls fade out after this long without moving the mouse.", "5 seconds", ["2 seconds", "3 seconds", "5 seconds", "10 seconds", "Never"]],
                ["timeFmt", "seg", "Time display", "Show time played and total length, or the time left.", "Played / total", ["Played / total", "Time left"]],
                ["titleFmt", "seg", "Title shows", "Clean title: “Show · S01E02 · Episode”. File name: the full original file name.", "Clean title", ["Clean title", "File name"]],
            ]),
            _G("On-screen messages", [
                ["osd", "toggle", "Show messages", "Brief messages such as “Volume 80%” or “Subtitle delay +0.2 s”.", True],
                ["osdSize", "slider", "Message size", "How big those messages are.", 13, {"min": 11, "max": 24, "step": 1, "unit": " px"}],
            ]),
        ]},
        {"id": "library", "label": "Library", "icon": "M3 6h6l2 2h10v11H3z", "groups": [
            _G("Folder", [
                ["libPath", "path", "Library folder", "The folder your movies, TV shows and anime live in. The hub lists what it finds there.", ""],
                ["autoScan", "toggle", "Update the library automatically", "GoodMPV scans the library on startup. Turn this on to also watch for new, renamed and deleted files while the app is open; changes are grouped together to avoid repeated scans.", True],
                ["posters", "toggle", "Official posters", "Shows each show’s and movie’s official poster. A poster.jpg in the folder always wins.", True],
            ]),
            _G("Ratings", [
                ["imdbRatingsPersonal", "toggle", "IMDb ratings fallback (personal use)", "When a title has an exact IMDb ID but Simkl has no IMDb score, download IMDb's official ratings dataset for local, personal non-commercial use only (about 9 MB initially, refreshed weekly when needed). Data is not shared or bundled. Terms: https://www.imdb.com/interfaces/", False],
            ]),
            _G("Layout", [
                ["libraryLayout", "layoutpick", "Library layout", "Choose the original shelves, Sidebar, immersive Cinema, episode Control Room, or Poster Wall. All use your same local library and connected account data.", "simkl", list(LIBRARY_LAYOUT_LABELS)],
                ["libraryMotion", "select", "Navigation motion", "Full animated navigation and player morphs, reduced fades, or immediate navigation. Respects your Windows animation preference.", "full", ["Full", "Reduced", "Off"]],
                ["secOrder", "order", "Section order", "The order of the sections in your library, top to bottom. Use the arrows to move a section up or down. Empty sections are always hidden.", "TV shows, Movies, Anime"],
            ]),
        ]},
        {"id": "accounts", "label": "Accounts", "icon": "M10 14a4 4 0 005.66 0l3-3a4 4 0 00-5.66-5.66l-1 1M14 10a4 4 0 00-5.66 0l-3 3a4 4 0 005.66 5.66l1-1", "accounts": True, "groups": [
            _G("Tracking options", [
                ["skPct", "slider", "Mark as watched at", "When you pass this point in an episode or movie, it is marked as watched on Simkl, or on MyAnimeList for anime if you connected it. The icon next to the bin in the player turns into a tick.", 75, {"min": 50, "max": 95, "step": 5, "unit": "%"}],
                ["skLib", "toggle", "Show your progress in the library", "Watched ticks and “next episode” in the library come from your connected accounts, so things you watch on other devices show up here.", True],
                ["skAnime", "toggle", "Track anime", "Sends the anime you watch to MyAnimeList if it’s connected, otherwise to Simkl.", True],
                ["skMovies", "toggle", "Track movies", "Sends movies to Simkl too, not only TV shows and anime.", True],
            ]),
            _G("Watch together (Syncplay)", [
                ["name", "line", "Your name", "What friends see in the room.", ""],
                ["spServer", "server", "Server", "Where rooms are hosted. The public Syncplay servers work with friends using regular Syncplay too. Pick “Custom…” for your own server.", "syncplay.pl:8995", ["syncplay.pl:8999", "syncplay.pl:8998", "syncplay.pl:8997", "syncplay.pl:8996", "syncplay.pl:8995", "Custom…"]],
                ["spReady", "toggle", "Only start when everyone is ready", "Playback waits until everyone in the room has ticked “I’m ready”.", True],
                ["spCatch", "toggle", "Gently correct small playback gaps", "On compatible media, temporarily adjust playback speed by up to 8% to close small, sustained position gaps. Return to the selected speed when back in step or when correction is not helping.", True],
                ["spRewind", "toggle", "Jump back to realign persistent drift", "On compatible media, allow a player that is persistently ahead to jump back to the room position so nobody misses a scene.", True],
                ["spLeave", "toggle", "Pause when someone leaves", "Pauses for everyone if a person disconnects.", False],
            ], "Open Watch together from the people icon in the player."),
        ]},
        {"id": "keys", "label": "Shortcuts", "icon": "M2 6h20v12H2zM6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10", "groups": [
            _G("Playing", [
                ["kPlay", "key", "Play / pause", "Starts or pauses playback. Mouse click shortcuts work over the video.", ["Space", "MouseMiddle", "MouseLeft"]],
                ["kSeekBack", "key", "Skip back", "Jumps back by the step set in Playback.", ["Left", "MouseLeft+WheelDown"]],
                ["kSeekFwd", "key", "Skip forward", "Jumps forward by the step set in Playback.", ["Right", "MouseLeft+WheelUp"]],
                ["kFrameBack", "key", "Previous frame", "Steps back one frame.", [","]],
                ["kFrameFwd", "key", "Next frame", "Steps forward one frame.", ["."]],
                ["kChapPrev", "key", "Previous chapter", "Jumps to the start of the previous chapter.", ["PgUp", "MouseRight+WheelDown"]],
                ["kChapNext", "key", "Next chapter", "Jumps to the start of the next chapter.", ["PgDown", "MouseRight+WheelUp"]],
                ["kSpeedUp", "key", "Faster", "Speeds playback up by 0.15. Hold it to keep going faster until you let go.", ["W"]],
                ["kSpeedDown", "key", "Slower", "Slows playback down by 0.15. Hold it to keep going slower until you let go.", ["S"]],
                ["kSpeedReset", "key", "Normal speed", "Puts playback back to normal speed (1×).", ["R"]],
            ], "Click + and press a key, a combination like Ctrl+F, or a mouse button. Release the left or right button to bind a plain click, "
               "or hold the left or right button and scroll for a scrolling shortcut. A row can have up to 6. Click a key to remove it; "
               "↺ puts a row back to how it was. The same key on two rows turns red. Esc cancels."),
            _G("Sound", [
                ["kVolUp", "key", "Volume up", "Turns the volume up by 5%. The mouse wheel over the video does the same, unless you give scrolling to another row.", ["Up"]],
                ["kVolDown", "key", "Volume down", "Turns the volume down by 5%.", ["Down"]],
                ["kMute", "key", "Mute", "Turns the sound off or back on.", ["M"]],
            ]),
            _G("Window and pages", [
                ["kFull", "key", "Fullscreen", "Enters or leaves fullscreen. A video double-click enters fullscreen, or returns to the Library mini-player when already fullscreen.", ["F", "F11"]],
                ["kEsc", "key", "Leave fullscreen / close a menu", "Closes an open menu, else leaves fullscreen.", ["Esc"]],
                ["kBack", "key", "Previous page", "Steps back a page: from the player to the library, from a show to the library. Also closes Settings and menus.", ["MouseBack"]],
                ["kFwd", "key", "Next page", "Goes forward again to the page you stepped back from; a video carries on where it stopped.", ["MouseForward"]],
            ]),
            _G("Picture", [
                ["kZoom", "key", "Move and zoom the picture", "Hold it, then drag with the left mouse button to move the picture, and scroll to zoom. Press it twice quickly to put the picture back to normal.", ["Z"]],
                ["kShot", "key", "Screenshot", "Saves the current frame to your screenshot folder.", ["Shift+S"]],
            ]),
            _G("Anime upscaling (Anime4K)", [
                ["kAnime4K", "key", "On / off", "Turns Anime4K on or off for the video you’re watching, whatever the setting says, so you can compare.", ["Ctrl+A"]],
                ["kAnime4KMode", "key", "Next mode", "Tries the next mode on the video you’re watching: Automatic, A, B, C, A+A, B+B, C+A. Turns upscaling on if it was off.", ["Ctrl+Shift+A"]],
                ["kA4k_A", "key", "Mode A", "Sharp, for most 1080p anime. Press it again to turn upscaling off.", ["Ctrl+1"]],
                ["kA4k_B", "key", "Mode B", "Softer, for 720p and anime with ringing around lines. Press it again to turn upscaling off.", ["Ctrl+2"]],
                ["kA4k_C", "key", "Mode C", "Cleans noise, for 480p and old DVDs. Press it again to turn upscaling off.", ["Ctrl+3"]],
                ["kA4k_AA", "key", "Mode A+A", "Mode A with a second pass, for very blurry video. Needs more from the graphics card.", ["Ctrl+4"]],
                ["kA4k_BB", "key", "Mode B+B", "Mode B with a second pass. Needs more from the graphics card.", ["Ctrl+5"]],
                ["kA4k_CA", "key", "Mode C+A", "Mode C, then a sharpening pass. Needs more from the graphics card.", ["Ctrl+6"]],
            ], "The same keys as Anime4K’s own guide. They act on the video you’re watching; Settings → Video has what happens by itself."),
            _G("Zoom (library and Settings)", [
                ["kLibIn", "key", "Zoom in", "Draws the library, or Settings while it's open, bigger. Ctrl and the mouse wheel work too.", ["Ctrl+=", "Ctrl++"]],
                ["kLibOut", "key", "Zoom out", "Draws the library, or Settings while it's open, smaller.", ["Ctrl+-"]],
                ["kLibReset", "key", "Zoom to 100%", "Puts the library, or Settings while it's open, back to normal size.", ["Ctrl+0"]],
            ]),
            _G("Tools", [
                ["kConsole", "key", "Debug console", "Shows everything GoodMPV is doing as it happens, with live playback stats and an mpv command line. Press it again or Esc to close.", ["`"]],
            ]),
        ]},
        {"id": "advanced", "label": "Advanced", "icon": "M8 6l-6 6 6 6M16 6l6 6-6 6", "groups": [
            _G("Performance", [
                ["cache", "select", "Read-ahead cache", "How much of the video is loaded ahead of time. More helps with network drives and high-bitrate 4K.", "Auto", ["Auto", "150 MB", "500 MB", "1 GB", "2 GB"]],
                ["netBuf", "select", "Network buffer", "How many seconds are buffered when playing from a network or the internet.", "30 s", ["10 s", "30 s", "60 s", "120 s"]],
            ]),
            _G("For experts", [
                ["extra", "text", "Extra mpv options", "Raw mpv.conf lines (name=value), one per line, added after your settings. Managed subtitle appearance options are ignored here so text subtitles always follow Subtitles > Look. Changes apply immediately with no restart.", ""],
                ["log", "toggle", "Write a log file", "Records what the player does, in the settings folder. Useful when reporting a problem.", False],
                ["cfg", "action", "Settings folder", "Opens the folder where your settings are stored.", "", "Open folder"],
                ["reset", "action", "Reset all settings", "Puts every setting back to its default. You will be asked to confirm.", "", "Reset all…"],
            ]),
            _G("Experimental", [
                ["oneWindow", "toggle", "One window (fixes a black Alt+Tab picture)", "Draws the interface inside the video window instead of as a separate window on top, so Alt+Tab and the taskbar always show what you see. Takes effect the next time GoodMPV starts.", False],
            ]),
        ]},
    ]


def _rows(sch):
    for tab in sch:
        for g in tab["groups"]:
            for r in g["rows"]:
                yield tab, g, r


class Settings(QObject):
    changed = Signal()
    valueChanged = Signal(str, "QVariant")
    resetRequested = Signal()
    LOCKED = ("simklToken", "simklRefresh", "skClient", "malToken", "malRefresh", "malClient", "ssKey", "spPass")      # kept locked in settings.json, see secret.py

    def __init__(self, parent=None):
        super().__init__(parent)
        from .paths import data_folder
        base = data_folder()
        self.folder = base
        self.path = os.path.join(base, "settings.json")
        self._schema = schema()
        self._defaults = {r["key"]: r["default"] for _, _, r in _rows(self._schema) if r["type"] != "action"}
        self._keyRows = [r for _, _, r in _rows(self._schema) if r["type"] == "key"]
        # values with no row in the window
        self._defaults.update({"miniWidth": 360, "miniX": 1.0, "miniY": 1.0, "librarySidebarCollapsed": False, "lastVolume": 70, "winW": 1280, "winH": 720, "lastScreen": "", "winX": None, "winY": None, "perShow": {},
                               "firstRun": True, "seenVersion": "", "a4kShows": {}, "scrollKeys": True, "leftClickKeys": True, "simklToken": "", "simklRefresh": "", "simklExpires": 0, "simklUser": "", "simklPicks": {}, "malOn": False, "malToken": "", "malRefresh": "", "malExpires": 0, "malUser": "", "malClient": "", "malPicks": {}, "wtSaved": [], "lastRoom": "", "skAuto": True, "skClient": "", "ssKey": "", "spPass": ""})
        self._v = copy.deepcopy(self._defaults)
        self._reducedMotion = _system_reduced_motion()
        plain = False
        try:
            with open(self.path, encoding="utf-8") as f:
                saved = json.load(f)
            self._v.update({k: v for k, v in saved.items() if k in self._defaults})
            for key in ("libraryLayout", "libraryMotion", "librarySidebarCollapsed", "miniWidth", "miniX", "miniY"):
                self._v[key] = _library_ui_value(key, self._v[key])
            if self._v["playbackCloseAction"] not in ("Ask each time", "Close GoodMPV", "Back to Library"):
                self._v["playbackCloseAction"] = "Ask each time"
            if type(self._v["forceSubStyle"]) is not bool:
                self._v["forceSubStyle"] = self._defaults["forceSubStyle"]
            for key in (*_A4K_CHOICES, "a4kShows"):
                self._v[key] = _a4k_value(key, self._v[key])
            locked = bool(saved.get("simklToken"))
            malLocked = bool(saved.get("malToken"))
            plain = any(saved.get(k) and not str(saved[k]).startswith(secret.MARK) for k in self.LOCKED)
            for k in self.LOCKED:
                self._v[k] = secret.unlock(self._v.get(k))
            if locked and not self._v["simklToken"]:       # a copy from someone else's PC: not signed in here
                self._v["simklUser"] = ""
            if malLocked and not self._v["malToken"]:
                self._v["malUser"], self._v["malOn"] = "", False
            if self._v.get("hwdec") not in HWDEC:          # older names, or anything unknown
                self._v["hwdec"] = _HWDEC_OLD.get(self._v.get("hwdec"), "Auto (recommended)")
            for r in self._keyRows:                      # shortcuts: a list of key names, else the default
                v = self._v.get(r["key"])
                if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                    self._v[r["key"]] = list(r["default"])
            if "kSpeedDown" not in saved:                # saved before the speed keys: S was Screenshot's, the rest only if free
                if self._v["kShot"] == ["S"]:
                    self._v["kShot"] = ["Shift+S"]
                new = ("kSpeedUp", "kSpeedDown", "kSpeedReset")
                used = {k for r in self._keyRows if r["key"] not in new for k in self._v[r["key"]]}
                for a in new:
                    self._v[a] = [k for k in self._v[a] if k not in used]
            if not saved.get("scrollKeys"):              # saved before scrolling could be a shortcut: add those once
                used = {k for r in self._keyRows for k in self._v[r["key"]]}
                for r in self._keyRows:
                    self._v[r["key"]] = self._v[r["key"]] + [k for k in r["default"] if "Wheel" in k and k not in used]
                self._v["scrollKeys"] = True
            if not saved.get("leftClickKeys"):            # left click used to be hard-wired to play/pause
                old_play = saved.get("kPlay")
                if not isinstance(old_play, list) or not all(isinstance(k, str) for k in old_play):
                    # A sparse legacy file uses the old default list; honour an explicit owner on another row.
                    self._v["kPlay"] = [k for k in self._defaults["kPlay"] if k != "MouseLeft"]
                if not any("MouseLeft" in self._v[r["key"]] for r in self._keyRows):
                    self._v["kPlay"].append("MouseLeft")
                self._v["leftClickKeys"] = True            # a later explicit unbind must stay unbound
            # Restoring Anime4K to an existing profile must not take keys the
            # user assigned while these rows were absent. Explicit old lists,
            # including [], stay as saved; only missing/corrupt rows get defaults.
            added = {r["key"] for r in self._keyRows if r["key"] in _A4K_ACTIONS
                     and not _valid_shortcut_list(saved.get(r["key"]))}
            used = {k for r in self._keyRows if r["key"] not in added for k in self._v[r["key"]]}
            for r in self._keyRows:
                if r["key"] in added:
                    keys = [k for k in r["default"] if k not in used]
                    self._v[r["key"]] = keys
                    used.update(keys)
        except (OSError, ValueError):
            pass
        self._snapshot = None
        self._devices = []
        self._fonts = []
        if plain:                                        # saved by an older version: lock the sign-ins now
            self.save()

    # ------------------------------------------------------------- store
    def get(self, key):
        return self._v.get(key, self._defaults.get(key))

    @Slot()
    def save(self, data=None):
        tmp = self.path + ".tmp"
        out = dict(self._v if data is None else data)
        for k in self.LOCKED:
            out[k] = secret.lock(out.get(k))
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)

    @Slot(str, "QVariant")
    def setKeep(self, key, value):
        """Change a value and save it at once, even while Settings is open: Cancel doesn't undo it,
        and other changes still waiting for Apply aren't saved with it (the zoom keys use this)."""
        if hasattr(value, "toVariant"):
            value = value.toVariant()
        value = _library_ui_value(key, _a4k_value(key, value))
        if key == "playbackCloseAction" and (not isinstance(value, str) or value not in ("Ask each time", "Close GoodMPV", "Back to Library")):
            value = "Ask each time"
        if self._snapshot is not None:
            self._snapshot[key] = value
            self.set(key, value)
            self.save(self._snapshot)
        else:
            self.set(key, value)

    def _values(self):
        return dict(self._v)

    # ------------------------------------------------------------- shortcuts
    _NICE = {"Left": "←", "Right": "→", "Up": "↑", "Down": "↓", "MouseBack": "Mouse Back", "MouseForward": "Mouse Forward",
             "MouseMiddle": "Middle mouse", "MouseLeft": "Left click", "MouseRight": "Right click",
             "WheelUp": "Scroll ↑", "WheelDown": "Scroll ↓", "PgDown": "PgDn", "Return": "Enter", "Del": "Delete", "Ins": "Insert"}

    def _keyActions(self):
        return [r["key"] for r in self._keyRows]
    keyActions = Property("QVariantList", _keyActions, constant=True)

    @Slot(int, int, result=str)
    def keyName(self, key, mods):
        """A key press as a name to save: 'F11', 'Ctrl+F', 'Space'. '' for a lone Shift, Ctrl..."""
        from PySide6.QtCore import QKeyCombination, Qt
        from PySide6.QtGui import QKeySequence
        key = int(getattr(key, "value", key))
        if key == 0 or key in {k.value for k in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr,
                                                 Qt.Key_CapsLock, Qt.Key_NumLock, Qt.Key_ScrollLock, Qt.Key_unknown)}:
            return ""
        mask = (Qt.ControlModifier | Qt.ShiftModifier | Qt.AltModifier | Qt.MetaModifier).value
        mv = int(getattr(mods, "value", mods)) & mask
        if 0x21 <= key <= 0x7E and not (0x30 <= key <= 0x39 or 0x41 <= key <= 0x5A):
            mv &= ~Qt.ShiftModifier.value          # "+" already says Shift: Ctrl++ rather than Ctrl+Shift++
        m = Qt.KeyboardModifier(mv)
        try:
            return QKeySequence(QKeyCombination(m, Qt.Key(key))).toString(QKeySequence.PortableText)
        except Exception:
            return ""

    @Slot(int, int, bool, result=str)
    def wheelName(self, buttons, mods, up):
        """Scrolling as a name to save: 'WheelUp', 'Ctrl+WheelDown', 'MouseRight+WheelUp' (button held)."""
        from PySide6.QtCore import Qt
        buttons, mods = int(buttons), int(mods)
        parts = [n for n, f in (("Ctrl", Qt.ControlModifier), ("Alt", Qt.AltModifier), ("Shift", Qt.ShiftModifier)) if mods & f.value]
        parts += [n for n, b in (("MouseLeft", Qt.LeftButton), ("MouseRight", Qt.RightButton)) if buttons & b.value]
        return "+".join(parts + ["WheelUp" if up else "WheelDown"])

    @Slot(str, result=str)
    def keyLabel(self, name):
        if "Wheel" in name:
            return " + ".join(self._NICE.get(p, p) for p in name.split("+"))
        return "+".join(self._NICE.get(p, p) for p in name.split("+")) if name not in self._NICE else self._NICE[name]

    @Slot(str, str, result=str)
    def bindKey(self, action, name):
        """Give `name` to `action`. Returns the other actions that have it too (shown red in both rows)."""
        cur = list(self.get(action) or [])
        if name not in cur:
            self.set(action, cur + [name])
        return self.keyClash(action, name)

    @Slot(str, str, result=str)
    def keyClash(self, action, name):
        """The labels of the other actions with the same key: 'Mute' or 'Mute, Screenshot'. '' = none."""
        return ", ".join(r["label"] for r in self._keyRows if r["key"] != action and name in (self.get(r["key"]) or []))

    @Slot(str, result=str)
    def keyOwner(self, name):
        """When several actions have a key, the first one in the list does the work."""
        return next((r["label"] for r in self._keyRows if name in (self.get(r["key"]) or [])), "")

    @Slot(str, str)
    def unbindKey(self, action, name):
        self.set(action, [x for x in (self.get(action) or []) if x != name])

    @Slot(str)
    def resetKey(self, action):
        if action in self._defaults:
            self.set(action, list(self._defaults[action]))

    values = Property("QVariantMap", _values, notify=changed)

    def _motionMode(self):
        value = self.get("libraryMotion")
        return "reduced" if value == "full" and getattr(self,"_reducedMotion",False) else value

    motionMode = Property(str, _motionMode, notify=changed)

    @Slot(str, "QVariant")
    def set(self, key, value):
        if hasattr(value, "toVariant"):
            value = value.toVariant()
        value = _library_ui_value(key, _a4k_value(key, value))
        if key == "playbackCloseAction" and (not isinstance(value, str) or value not in ("Ask each time", "Close GoodMPV", "Back to Library")):
            value = "Ask each time"
        if isinstance(value, float) and value.is_integer() and isinstance(self._defaults.get(key), int):
            value = int(value)
        if self._v.get(key) == value:
            return
        self._v[key] = value
        self.changed.emit()
        self.valueChanged.emit(key, value)
        if self._snapshot is None:      # changed from the player (menu, volume): save straight away
            self.save()

    # Settings window session: open -> live edits -> cancel / apply / done
    @Slot()
    def begin(self):
        self._snapshot = copy.deepcopy(self._v)

    @Slot()
    def apply(self):
        self.save()
        self._snapshot = copy.deepcopy(self._v)

    @Slot()
    def done(self):
        self.save()
        self._snapshot = None

    @Slot()
    def cancel(self):
        if self._snapshot is None:
            return
        old, self._snapshot = self._snapshot, None
        for k, v in old.items():
            if self._v.get(k) != v:
                self._v[k] = v
                self.valueChanged.emit(k, v)
        self.changed.emit()

    @Slot(result=bool)
    def dirty(self):
        return self._snapshot is not None and self._snapshot != self._v

    @Slot(str)
    def resetTab(self, tab_id):
        for tab, _, r in _rows(self._schema):
            if tab["id"] == tab_id and r["key"] in self._defaults:
                self.set(r["key"], copy.deepcopy(self._defaults[r["key"]]))

    @Slot()
    def resetAll(self):
        keep = {"winW", "winH", "lastScreen", "winX", "winY"}
        for k, v in self._defaults.items():
            if k not in keep:
                self.set(k, copy.deepcopy(v))
        self.save()
        if self._snapshot is not None:
            self._snapshot = copy.deepcopy(self._v)

    @Slot()
    def openFolder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder))

    # ------------------------------------------------------------- per-show memory
    @Slot(str, str, str)
    def rememberShow(self, show, kind, lang):
        """kind 'audio' or 'sub'; lang is a language code or 'off'."""
        if not show or not self.get("audRemember" if kind == "audio" else "subRemember"):
            return
        per = copy.deepcopy(self.get("perShow"))
        per.setdefault(show, {})[kind] = lang
        self.set("perShow", per)

    @Slot(str, str)
    def forgetShow(self, show, kind):
        per = copy.deepcopy(self.get("perShow"))
        if show in per:
            per[show].pop(kind, None)
            if not per[show]:
                per.pop(show)
        self.set("perShow", per)

    @Slot(str, result="QVariantList")
    def savedShows(self, kind):
        from .player import lang_name
        return [{"show": s, "lang": "Off" if d[kind] == "off" else lang_name(d[kind])}
                for s, d in sorted(self.get("perShow").items()) if kind in d]

    # ------------------------------------------------------------- model for QML
    def setDevices(self, devices):
        self._devices = devices
        self.changed.emit()

    def _model(self):
        if not self._fonts:
            have = set(QFontDatabase.families())
            self._fonts = [f for f in ["Segoe UI", "Inter", "Arial", "Noto Sans", "Calibri", "Verdana", "Tahoma"] if f in have] or ["Segoe UI"]
        out = []
        for tab in self._schema:
            t = {"id": tab["id"], "label": tab["label"], "icon": tab["icon"], "groups": []}
            for g in tab["groups"]:
                rows = []
                for r in g["rows"]:
                    row = dict(r)
                    if r["key"] == "libraryLayout":
                        row["optIds"] = list(LIBRARY_LAYOUTS)
                    elif r["key"] == "libraryMotion":
                        row["optIds"] = list(LIBRARY_MOTIONS)
                    elif r["type"] == "device":
                        row["type"] = "select"
                        row["opts"] = [d["name"] for d in self._devices] or ["Autoselect device"]
                        row["optIds"] = [d["id"] for d in self._devices] or ["auto"]
                    elif r["type"] == "monitor":
                        from PySide6.QtGui import QGuiApplication
                        scr = QGuiApplication.screens()
                        prim = QGuiApplication.primaryScreen()
                        row["type"] = "select"
                        row["opts"] = ["Where it was closed", "Primary monitor"] + [
                            f"{screen_label(x)}{'  (primary)' if x is prim else ''}" for x in scr]
                        row["optIds"] = ["last", "primary"] + [screen_key(x) for x in scr]
                    elif r["type"] == "font":
                        row["type"] = "select"
                        row["opts"] = self._fonts
                    rows.append(row)
                t["groups"].append({"title": g["title"], "note": g["note"], "rows": rows})
            out.append(t)
        return out

    model = Property("QVariantList", _model, notify=changed)


# ------------------------------------------------------------------ mpv side
def _num(s):
    return float(str(s).split(" ")[0].rstrip("%"))


def mpv_options(v):
    """All mpv properties that follow from the settings, as {name: value}."""
    force_sub_style = v.get("forceSubStyle", True) is not False
    scale = {
        "Fast": {"scale": "bilinear", "cscale": "bilinear", "dscale": "bilinear"},
        "Standard": {"scale": "lanczos", "cscale": "lanczos", "dscale": "hermite"},
        "High quality": {"scale": "ewa_lanczossharp", "cscale": "ewa_lanczossharp", "dscale": "mitchell",
                         "hdr-compute-peak": "yes"},
    }[v["scale"]]
    cache = {"Auto": None, "150 MB": "150MiB", "500 MB": "500MiB", "1 GB": "1GiB", "2 GB": "2GiB"}[v["cache"]]
    o = {
        "screenshot-format": v["shotFmt"].lower(),
        "screenshot-directory": v["shotDir"],
        "save-position-on-quit": "yes" if v["resume"] else "no",
        "keep-open": "yes" if v["autoNext"] else "always",
        "loop-file": "inf" if v["loop"] == "File" else "no",
        "loop-playlist": "inf" if v["loop"] == "Playlist" else "no",
        "hr-seek": "yes" if v["exact"] else "default",
        "hwdec": hwdec_for(v["hwdec"], v.get("gpuApi")),
        "deband": "yes" if v["deband"] else "no",
        "interpolation": "yes" if v["interp"] else "no",
        "tscale": "oversample",
        # Same timing as mpv.net (audio clock): on high-refresh screens display-sync makes mpv
        # redraw every refresh, which heavy scalers can't keep up with. Smooth motion
        # (interpolation) needs display-sync, so it switches it on only when asked for.
        "video-sync": "display-resample" if v["interp"] else "audio",
        "gpu-api": {"Vulkan": "vulkan", "Direct3D 11": "d3d11", "Auto": "auto"}.get(v.get("gpuApi"), "vulkan"),
        "deinterlace": {"Auto": "auto", "Always": "yes", "Off": "no"}[v["deint"]],
        "tone-mapping": {"Auto": "auto", "BT.2390": "bt.2390", "Hable": "hable", "Reinhard": "reinhard"}[v["tonemap"]],
        "vf": "" if v["dovi"] else "format:dolbyvision=no",
        "target-colorspace-hint": "yes" if v["hdrPass"] else "no",
        "target-peak": int(v["peak"]) if v["hdrPass"] else 203,
        # SDR screen: map everything to standard SDR (BT.709 / BT.1886, 203 nits), as in mpv.net
        "target-trc": "auto" if v["hdrPass"] else "bt.1886",
        "target-prim": "auto" if v["hdrPass"] else "bt.709",
        "audio-device": v["device"] or "auto",
        "audio-channels": {"Auto": "auto-safe", "Stereo": "stereo", "5.1": "5.1", "7.1": "7.1"}[v["channels"]],
        "audio-exclusive": "yes" if v["exclusive"] else "no",
        "audio-spdif": "ac3,eac3,dts,dts-hd,truehd" if v["passthrough"] else "",
        "volume-max": int(_num(v["volMax"])),
        "sub-auto": {"Similar names": "fuzzy", "Exact name only": "exact", "Off": "no"}[v["extLoad"]],
        "sub-font": v["font"],
        "sub-scale": round(v["subSize"] / 100.0, 2),
        "sub-color": v["subColor"],
        "sub-outline-size": float(v["outline"]),
        "sub-shadow-offset": 1.5 if v["shadow"] else 0,
        # 4% is mpv's normal spot; higher values lift subtitles, lower ones shrink the bottom margin
        "sub-pos": 100 - max(0, int(v["subPos"]) - 4),
        "sub-margin-y": 22 if int(v["subPos"]) >= 4 else round(22 * int(v["subPos"]) / 4),
        # strip removes author styles and inline tags. no leaves the ASS script
        # intact; mpv still uses the configured Look for unstyled plain text.
        "sub-ass-override": "strip" if force_sub_style else "no",
        "sub-shaper": "complex",
        "sub-vsfilter-bidi-compat": "no",
        "sub-font-provider": "auto",
        "embeddedfonts": "no" if force_sub_style else "yes",
        "cache-secs": int(_num(v["netBuf"])),
        **scale,
    }
    if cache:
        o["demuxer-max-bytes"] = cache
    return o


def extra_options(text):
    out = {}
    for line in str(text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" in line:
            k, val = line.split("=", 1)
            k = k.strip().lstrip("-")
            if k:
                out[k] = val.strip()
    return out


def show_prefs(v, path, show):
    """This show's remembered choices (also under the older, name-only key)."""
    from .player import pretty_title
    all_ = v.get("perShow") or {}
    if show and show in all_:
        return all_[show]
    t = pretty_title(os.path.basename(path or ""))
    old = t.split(" · ")[0] if " · S" in t else ""
    return all_.get(old, {}) if old else {}


def track_langs(v, path, show):
    """alang / slang for one file, from the language settings and the per-show memory."""
    anime = "anime" in path.lower().replace("\\", "/")
    want = v["audAnime"] if anime else v["audOther"]
    alang = "" if want == "Original language" else ",".join(lang_codes(want))
    per = show_prefs(v, path, show)
    if v["audRemember"] and per.get("audio"):
        alang = ",".join(lang_codes(per["audio"])) if per["audio"] != "off" else alang
    sub = v["subLang"]
    sid = None
    slang = ",".join(lang_codes(sub)) if sub != "Off" else ""
    if sub == "Off":
        sid = "no"
    if v["subRemember"] and per.get("sub"):
        if per["sub"] == "off":
            sid = "no"
        else:
            slang, sid = ",".join(lang_codes(per["sub"])), None
    opts = {"alang": alang, "slang": slang}
    if sid:
        opts["sid"] = sid
    else:
        opts["sid"] = "auto"
    return opts
