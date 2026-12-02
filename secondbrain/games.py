"""Is a game running? Then Second Brain doesn't look at the screen.

The rule book's default says watching stops during games; it was written down but never
built (found by the cost study, 2026-11-20). This is Second Brain's own check, modelled
on how Jarvis does it (`Jarvis\\jarvis\\games.py`, read, not imported). It never touches
the graphics card or its counters: only the process list, one file path and one
Windows call.

What counts as a game (any one), except programs on the never list (browsers, players,
launchers, Windows' own windows, Second Brain and Jarvis themselves):
1. a known game's .exe runs anywhere (cs2.exe, FortniteClient-Win64-Shipping.exe ...),
   or an Unreal Engine game build (*-Win64-Shipping.exe), plus `[games] extra`;
2. the program in front lives in a games library (Steam's steamapps\\common, or a folder
   named Games, XboxGames, Epic Games, Riot Games ...) or has game engine files next to
   it (UnityPlayer.dll, steam_api64.dll);
3. Windows says a full-screen Direct3D program runs (SHQueryUserNotificationState), the
   kind of full-screen exclusive mode games use.
2 and 3 keep that program counted as a game until it exits, so alt-tabbing out of a
game doesn't start the watching. A game counts until `hold_s` after it is gone.

Cost: one check reads the process names (a few ms) and runs at most every
`interval_s` (2 s)."""
from __future__ import annotations

import ctypes
import logging
import os
import re
import time

log = logging.getLogger("secondbrain.games")

KNOWN: dict[str, str] = {
    "cs2.exe": "Counter-Strike 2", "csgo.exe": "Counter-Strike",
    "fortniteclient-win64-shipping.exe": "Fortnite",
    "fortniteclient-win64-shipping_eac.exe": "Fortnite",
    "fortniteclient-win64-shipping_be.exe": "Fortnite",
    "fortniteclient-win64-shipping_eac_eos.exe": "Fortnite",
    "fc24.exe": "EA SPORTS FC 24", "fc25.exe": "EA SPORTS FC 25",
    "fc26.exe": "EA SPORTS FC 26", "fc27.exe": "EA SPORTS FC 27",
    "fifa21.exe": "FIFA 21", "fifa22.exe": "FIFA 22", "fifa23.exe": "FIFA 23",
    "valorant-win64-shipping.exe": "VALORANT", "r5apex.exe": "Apex Legends",
    "r5apex_dx12.exe": "Apex Legends", "gta5.exe": "Grand Theft Auto V",
    "gta5_enhanced.exe": "Grand Theft Auto V", "rdr2.exe": "Red Dead Redemption 2",
    "cyberpunk2077.exe": "Cyberpunk 2077", "eldenring.exe": "Elden Ring",
    "overwatch.exe": "Overwatch 2", "rocketleague.exe": "Rocket League",
    "dota2.exe": "Dota 2", "tslgame.exe": "PUBG", "cod.exe": "Call of Duty",
    "league of legends.exe": "League of Legends", "rainbowsix.exe": "Rainbow Six Siege",
    "rainbowsix_vulkan.exe": "Rainbow Six Siege", "destiny2.exe": "Destiny 2",
    "bf2042.exe": "Battlefield 2042", "bf6.exe": "Battlefield 6",
    "helldivers2.exe": "Helldivers 2", "starfield.exe": "Starfield",
    "bg3.exe": "Baldur's Gate 3", "bg3_dx11.exe": "Baldur's Gate 3",
    "hogwartslegacy.exe": "Hogwarts Legacy", "forzahorizon5.exe": "Forza Horizon 5",
    "witcher3.exe": "The Witcher 3", "robloxplayerbeta.exe": "Roblox",
    "minecraft.windows.exe": "Minecraft", "diablo iv.exe": "Diablo IV",
    "wow.exe": "World of Warcraft", "cities2.exe": "Cities: Skylines II",
}

NEVER: frozenset[str] = frozenset({
    # browsers
    "brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe",
    "arc.exe", "chromium.exe", "msedgewebview2.exe", "zen.exe",
    # video and music players
    "vlc.exe", "mpc-hc64.exe", "mpc-be64.exe", "mpv.exe", "potplayer64.exe",
    "potplayermini64.exe", "wmplayer.exe", "microsoft.media.player.exe", "video.ui.exe",
    "netflix.exe", "plex.exe", "kodi.exe", "stremio.exe", "spotify.exe", "applemusic.exe",
    # wallpapers (Wallpaper Engine lives in steamapps\common)
    "wallpaper32.exe", "wallpaper64.exe", "webwallpaper32.exe", "lively.exe",
    # Windows itself
    "explorer.exe", "dwm.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "applicationframehost.exe", "systemsettings.exe",
    "taskmgr.exe", "windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
    "snippingtool.exe", "screenclippinghost.exe", "lockapp.exe",
    # overlays, recording, chat
    "nvidia overlay.exe", "nvidia app.exe", "obs64.exe", "discord.exe", "gamebar.exe",
    "xboxpcapp.exe", "msiafterburner.exe", "rtss.exe",
    # office and work apps that are never games
    "excel.exe", "winword.exe", "powerpnt.exe", "outlook.exe", "olk.exe", "code.exe",
    "notepad.exe", "whatsapp.exe", "whatsapp.root.exe", "acrobat.exe", "acrord32.exe",
    # Claude, Second Brain and Jarvis
    "claude.exe", "python.exe", "pythonw.exe", "llama-server.exe", "whisper-server.exe",
    # launchers and stores
    "steam.exe", "steamwebhelper.exe", "gameoverlayui.exe", "gameoverlayui64.exe",
    "epicgameslauncher.exe", "eadesktop.exe", "ubisoftconnect.exe", "upc.exe",
    "battle.net.exe", "riotclientservices.exe", "riotclientux.exe", "leagueclient.exe",
    "leagueclientux.exe", "gogalaxy.exe", "galaxyclient.exe", "launcher.exe",
})

NEVER_FOLDERS: tuple[str, ...] = (
    "\\wallpaper_engine\\", "\\steamworks shared\\", "\\_commonredist\\",
    "\\commonredist\\", "\\directxredist\\", "\\redist\\", "\\_redist\\",
    "\\epic games\\launcher\\", "\\epic online services\\", "\\riot client\\",
    "\\rockstar games\\launcher\\", "\\rockstar games\\social club\\", "\\easyanticheat\\",
    "\\battleye\\", "\\crashreporter\\", "\\__installer\\",
)

_HELPER = re.compile(
    r"launcher|bootstrap|setup|install|unins|redist|prereq|crashhandler|crashreport|"
    r"crashpad|reporter|updater|patcher|helper|service|easyanticheat|beservice|battleye|"
    r"vcredist", re.I)

GAME_FOLDERS = frozenset({"games", "xboxgames", "epic games", "ea games", "origin games",
                          "riot games", "rockstar games", "gog games"})
ENGINE_FILES = ("unityplayer.dll", "steam_api64.dll", "steam_api.dll")
_SHIPPING = re.compile(r"-win(64|gdk)-shipping(_\w+)?\.exe$", re.I)

QUNS_RUNNING_D3D_FULL_SCREEN = 3


def _exe(s) -> str:
    s = str(s or "").strip().lower()
    return "" if not s else (s if s.endswith(".exe") else s + ".exe")


def _pretty(stem: str) -> str:
    stem = stem[:-4] if stem.lower().endswith(".exe") else stem
    stem = re.sub(r"(?i)-win(64|gdk)-shipping(_\w+)?$", "", stem)
    return re.sub(r"[-_]+", " ", stem).strip() or stem


class WinSources:
    """The real world, read only."""

    def list_procs(self) -> list[tuple[int, str]]:
        import psutil
        return [(p.pid, p.info["name"]) for p in psutil.process_iter(["name"])
                if p.info.get("name")]

    def path_of(self, pid: int) -> str | None:
        try:
            import psutil
            return psutil.Process(pid).exe() or None
        except Exception:
            return None

    @staticmethod
    def has_file(folder: str, name: str) -> bool:
        return os.path.isfile(os.path.join(folder, name))

    def fullscreen_d3d(self) -> bool:
        try:
            v = ctypes.c_int(0)
            fn = ctypes.windll.shell32.SHQueryUserNotificationState
            if fn(ctypes.byref(v)) != 0:
                return False
            return v.value == QUNS_RUNNING_D3D_FULL_SCREEN
        except Exception:
            return False


class GameCheck:
    """`current(fg_pid, fg_exe)` gives the name of the game running now, or None.
    `sources` and `clock` are fakes in tests."""

    def __init__(self, *, extra=(), never=(), interval_s: float = 2.0, hold_s: float = 10.0,
                 sources=None, clock=time.monotonic):
        self.known = dict(KNOWN)
        for e in extra or ():
            n = _exe(e)
            if n:
                self.known.setdefault(n, _pretty(str(e).strip()))
        self.never = set(NEVER) | {n for n in (_exe(x) for x in never or ()) if n}
        for n in self.never:
            self.known.pop(n, None)
        self.interval_s = max(0.0, float(interval_s))
        self.hold_s = max(0.0, float(hold_s))
        self.sources = sources or WinSources()
        self.clock = clock
        self.game: str | None = None
        self.why: str = ""
        self._checked = float("-inf")
        self._last_seen = float("-inf")
        self._sticky: dict[int, tuple[str, str, str]] = {}  # pid -> (exe, game, why)
        self._paths: dict[tuple[int, str], tuple[str, str] | None] = {}
        self._dirs: dict[str, bool] = {}
        self._errors = 0

    def current(self, fg_pid: int | None = None, fg_exe: str = "") -> str | None:
        now = self.clock()
        if now - self._checked < self.interval_s:
            return self.game
        self._checked = now
        try:
            found = self._check(fg_pid, _exe(fg_exe))
            self._errors = 0
        except Exception:
            self._errors += 1
            if self._errors in (1, 10, 100):
                log.warning("games: check failed (%d times)", self._errors, exc_info=True)
            return self.game
        if found:
            self._last_seen = now
            if found[0] != self.game:
                self.game, self.why = found
                log.info("games: %s is running (%s); not looking", self.game, self.why)
        elif self.game is not None and now - self._last_seen >= self.hold_s:
            log.info("games: %s ended; looking again", self.game)
            self.game, self.why = None, ""
        return self.game

    def _check(self, fg_pid, fg_exe):
        procs = self.sources.list_procs()
        shown = {pid: (name or "") for pid, name in procs}
        names = {pid: name.lower() for pid, name in shown.items()}
        # 2 and 3 count until that program exits
        self._sticky = {pid: v for pid, v in self._sticky.items() if names.get(pid) == v[0]}
        found = []
        for pid, n in names.items():
            if n in self.never:
                continue
            if n in self.known:
                found.append((self.known[n], f"known game, {n}"))
            elif _SHIPPING.search(n) and not _HELPER.search(n[:-4]):
                found.append((_pretty(shown[pid]), f"Unreal Engine game, {n}"))
        if fg_pid and fg_exe and fg_exe not in self.never and fg_pid not in self._sticky:
            hit = self._library_game(fg_pid, fg_exe)
            if hit:
                self._sticky[fg_pid] = (fg_exe, hit[0], hit[1])
            elif self.sources.fullscreen_d3d():
                self._sticky[fg_pid] = (fg_exe, _pretty(shown.get(fg_pid) or fg_exe),
                                        f"full-screen Direct3D, {fg_exe}")
        for exe, game, why in self._sticky.values():
            found.append((game, why))
        if not found:
            return None
        for game, why in found:             # keep the game already showing
            if game == self.game:
                return game, why
        return found[0]

    def _library_game(self, pid: int, exe: str):
        key = (pid, exe)
        if key in self._paths:
            return self._paths[key]
        if len(self._paths) > 500:
            self._paths.clear()
        res = None
        if not _HELPER.search(exe[:-4]):
            path = self.sources.path_of(pid)
            if path:
                res = self._classify_path(path, exe)
        self._paths[key] = res
        return res

    def _classify_path(self, path: str, exe: str):
        parts = [p for p in re.split(r"[\\/]+", path) if p]
        low = [p.lower() for p in parts]
        joined = "\\" + "\\".join(low) + "\\"
        windir = os.environ.get("SystemRoot", r"C:\Windows").lower()
        if path.lower().startswith(windir + "\\") or any(f in joined for f in NEVER_FOLDERS):
            return None
        for i in range(len(low) - 3):
            if low[i] == "steamapps" and low[i + 1] == "common":
                return _pretty(parts[i + 2]), f"in a games library, {exe}"
        for i in range(len(low) - 3, -1, -1):
            if low[i] in GAME_FOLDERS and low[i + 1] not in GAME_FOLDERS:
                return _pretty(parts[i + 1]), f"in a games library, {exe}"
        folder = os.path.dirname(path)
        if folder:
            k = folder.lower()
            if k not in self._dirs:
                if len(self._dirs) > 2000:
                    self._dirs.clear()
                self._dirs[k] = any(self._safe_has(folder, f) for f in ENGINE_FILES)
            if self._dirs[k]:
                return _pretty(parts[-2] if len(parts) >= 2 else exe), \
                    f"game engine files next to {exe}"
        return None

    def _safe_has(self, folder, name) -> bool:
        try:
            return bool(self.sources.has_file(folder, name))
        except Exception:
            return False
