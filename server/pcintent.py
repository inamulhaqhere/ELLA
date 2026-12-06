"""ELLA · pcintent — what a spoken sentence means for the computer.

One parser, used by the panel, the HUD and the desktop app, so "awaaz tez
karo", "volume up" and "screen brighter" all reach the same action. It is
deliberately conservative: a sentence that is really a question about the
computer ("battery kya hai?" asked out of curiosity) still matches, but
ordinary conversation never does — no match means the normal chat answers.
"""
from __future__ import annotations

import re
from typing import Any

from . import pc

_NUM = {"ek": 1, "one": 1, "do": 2, "two": 2, "teen": 3, "three": 3, "char": 4,
        "four": 4, "paanch": 5, "five": 5, "chhe": 6, "six": 6, "saat": 7,
        "seven": 7, "aath": 8, "eight": 8, "nau": 9, "nine": 9, "das": 10, "ten": 10,
        "pandrah": 15, "fifteen": 15, "bees": 20, "twenty": 20, "tees": 30,
        "thirty": 30, "pachas": 50, "fifty": 50, "sau": 100, "hundred": 100}

_APP_WORDS = ("chrome", "browser", "edge", "firefox", "notepad", "calculator", "calc",
              "paint", "cmd", "terminal", "powershell", "explorer", "files", "spotify",
              "vscode", "vs code", "code", "word", "excel", "powerpoint", "outlook",
              "whatsapp", "telegram", "steam", "discord", "settings", "camera")

_FOLDERS = {
    "downloads": "Downloads", "download": "Downloads", "desktop": "Desktop",
    "documents": "Documents", "document": "Documents", "pictures": "Pictures",
    "photos": "Pictures", "music": "Music", "videos": "Videos",
}

YES = re.compile(r"\b(haan|han|ha|yes|yeah|yep|ok|okay|theek|thik|allow|karo|kar do|"
                 r"chalo|chalta|sure|bilkul|go ahead|do it)\b", re.I)
NO = re.compile(r"\b(nahi|nahin|na|no|nope|cancel|mat karo|rehne do|stop|ruko|"
                r"band karo|dont|don't)\b", re.I)


def _num(word: str, default: int = 0) -> int:
    w = str(word or "").strip().lower()
    if w.isdigit():
        return int(w)
    return _NUM.get(w, default)


def affirmative(text: str) -> bool:
    t = str(text or "").strip()
    if not t or len(t) > 60:
        return False
    if NO.search(t) and not YES.search(t):
        return False
    return bool(YES.search(t))


def negative(text: str) -> bool:
    t = str(text or "").strip()
    return bool(t) and len(t) <= 60 and bool(NO.search(t))


def _hit(action: str, args: dict[str, Any], spoken: str) -> dict[str, Any]:
    spec = pc.REGISTRY.get(action)
    return {"action": action, "args": args, "spoken": spoken,
            "tier": spec.tier if spec else "safe",
            "label": spec.label if spec else action,
            "needsConfirm": bool(spec and spec.tier != "safe")}


def _folder(name: str) -> str:
    import os
    from pathlib import Path
    home = Path.home()
    for key, real in _FOLDERS.items():
        if name.startswith(key):
            return str(home / real)
    return os.path.expanduser(name)


def interpret(text: str) -> dict[str, Any] | None:
    """Return {action, args, spoken, tier, needsConfirm} or None."""
    raw = str(text or "").strip()
    if not raw or len(raw) > 300:
        return None
    s = re.sub(r"^(hey |hi |ok |arre )?(ella|aila)[,\s]+", "", raw, flags=re.I).strip()
    low = s.lower().rstrip(".!")
    said = s.rstrip(".!?").strip()

    # ── AI first: "gpt se poocho …" must not fall through to app_open ──
    m = re.search(r"\b(?:compare|muqabla)\b.*\b(gpt|claude|gemini|models?|ais?)\b", low) \
        or re.search(r"\b(gpt|claude|gemini)\b.*\b(compare|dono se|sab se poocho|saath)\b", low)
    if m:
        q = re.sub(r"^.*?\b(compare|muqabla|saath|se poocho)\b[:\s]*", "", said, flags=re.I).strip()
        return _hit("ai_compare", {"q": q or said}, "Dono models se poochh rahi hoon")
    m = re.search(r"\b(gpt|chatgpt|claude|gemini|openrouter)\b.*\b(se )?(pooch|ask|batao|se poocho)\b", low) \
        or re.search(r"^(ask|pooch)\s+(gpt|claude|gemini)\s+(.+)", low)
    if m:
        q = re.sub(r"^(ask|pooch)\s+\w+\s+", "", said, flags=re.I)
        q = re.sub(r"^.*?\bse poocho\b[:\s]*", "", q, flags=re.I)
        return _hit("ai_ask", {"q": q or said}, "Poochh rahi hoon")
    m = re.search(r"\btranslate\b.*\b(into|me|mein)\b\s+(.+)$", low)
    if m:
        target = m.group(2).strip().rstrip(".!")
        body = re.sub(r"\btranslate\b.*$", "", said, flags=re.I).strip(" ,:")
        return _hit("translate", {"text": body, "to": target.title()}, f"{target} me translate kar rahi hoon")

    # ── sound ──
    if re.search(r"\b(mute|chup|silent|sann)\b", low):
        return _hit("volume_step", {"dir": "mute"}, "Mute kar diya")
    m = re.search(r"\b(?:volume|awaaz|awaz|sound|aawaz)\b.*?\b(\d{1,3})\b", low) \
        or re.search(r"\b(\d{1,3})\s*(?:percent|%)\b.*\b(?:volume|awaaz)\b", low)
    if m:
        return _hit("volume_set", {"level": int(m.group(1))}, f"Volume {m.group(1)} percent")
    if re.search(r"\b(?:volume|awaaz|awaz|sound|aawaz)\b", low) and \
            re.search(r"\b(tez|barha|badha|up|louder|increase|full)\b", low):
        return _hit("volume_step", {"dir": "up"}, "Awaaz tez kar di")
    if re.search(r"\b(?:volume|awaaz|awaz|sound|aawaz)\b", low) and \
            re.search(r"\b(dheemi|dheema|kam|ghata|down|decrease|low|halki)\b", low):
        return _hit("volume_step", {"dir": "down"}, "Awaaz dheemi kar di")
    if re.search(r"\b(next|agla|agli)\b.*\b(song|track|gana|gaana)\b", low) or \
            re.fullmatch(r"(next|agla)\s*(track|song)?", low):
        return _hit("media", {"key": "next"}, "Agla track")
    if re.search(r"\b(previous|pichla|pichhla)\b.*\b(song|track|gana)\b", low):
        return _hit("media", {"key": "prev"}, "Pichla track")
    if re.search(r"\b(pause|rok do|roko)\b", low) and re.search(r"\b(song|music|gana|playback)\b", low):
        return _hit("media", {"key": "play"}, "Pause")
    if re.search(r"\b(play|chalao|bajao)\b", low) and re.search(r"\b(song|music|gana|playback)\b", low):
        return _hit("media", {"key": "play"}, "Play")

    # ── display ──
    m = re.search(r"\b(?:brightness|screen|roshni|display)\b.*?\b(\d{1,3})\b", low)
    if m:
        return _hit("brightness_set", {"level": int(m.group(1))}, f"Screen {m.group(1)} percent")
    if re.search(r"\b(brightness|screen|roshni)\b", low) and re.search(r"\b(tez|full|barha|badha)\b", low):
        return _hit("brightness_set", {"level": 90}, "Screen tez kar di")
    if re.search(r"\b(brightness|screen|roshni)\b", low) and re.search(r"\b(kam|dheemi|dim|ghata)\b", low):
        return _hit("brightness_set", {"level": 25}, "Screen dheemi kar di")
    if re.search(r"\b(screenshot|screen ?shot|screen shot)\b", low):
        return _hit("screenshot", {}, "Screenshot le rahi hoon")
    if re.search(r"\b(lock|band kar do screen|screen off)\b", low) and \
            re.search(r"\b(screen|pc|computer|system)\b", low):
        return _hit("screen_lock", {}, "Screen lock kar rahi hoon")

    # ── power (before apps: "pc shutdown karo" is not an app) ──
    if re.search(r"\b(shutdown|shut down|power off|band kar do pc|pc band)\b", low):
        return _hit("power", {"mode": "shutdown"}, "System shut down kar rahi hoon")
    if re.search(r"\b(restart|reboot|dubara chalu)\b", low):
        return _hit("power", {"mode": "restart"}, "Restart kar rahi hoon")
    if re.search(r"\b(sleep|sula do|suspend)\b", low) and re.search(r"\b(pc|computer|system|laptop)\b", low):
        return _hit("power", {"mode": "sleep"}, "Sleep me bhej rahi hoon")

    # ── files (before generic "kholo") ──
    m = re.search(r"^(?:find|dhundo|dhoondo|search)\s+(?:file\s+)?(.+)$", low)
    if m:
        return _hit("file_find", {"query": m.group(1).strip()}, f"{m.group(1).strip()} dhoondh rahi hoon")
    m = re.search(r"^(.{2,60}?)\s+(?:file|folder|fayl)\s*(?:dhundo|dhoondo|find karo|search karo)$", low)
    if m:
        return _hit("file_find", {"query": m.group(1).strip()}, f"{m.group(1).strip()} dhoondh rahi hoon")
    m = re.search(r"\b(?:make|banao|create)\b.*\bfolder\b\s*(?:named|called|ka naam)?\s*([\w .\-]{2,60})", low) \
        or re.search(r"\bfolder\b\s*([\w .\-]{2,60})\s*(?:banao|create karo)", low)
    if m:
        name = m.group(1).strip()
        return _hit("folder_mkdir", {"path": _folder(name) if name.lower() in _FOLDERS else name},
                    f"Folder {name} bana rahi hoon")
    if re.search(r"\b(clipboard|clip)\b", low) and re.search(r"\b(padho|read|batao|kya hai)\b", low):
        return _hit("clipboard_read", {}, "Clipboard padh rahi hoon")
    m = re.search(r"\bclipboard\b.*\b(?:likho|write|rakho|copy karo)\b[:\s]*(.+)$", low)
    if m:
        return _hit("clipboard_write", {"text": m.group(1).strip()}, "Copy kar diya")
    m = re.search(r"^(.+?)\s+ko\s+(.+?)\s+(copy|move|le jao)\s*(karo)?$", low)
    if m:
        act = "file_copy" if m.group(3) == "copy" else "file_move"
        return _hit(act, {"src": m.group(1).strip(), "dst": _folder(m.group(2).strip())},
                    f"{m.group(1).strip()} {act.split('_')[1]} kar rahi hoon")
    m = re.search(r"^(.+?)\s+(?:ko\s+)?(?:delete|hata do|mita do)\s*(karo)?$", low)
    if m and ("file" in low or "." in m.group(1)):
        return _hit("file_delete", {"path": m.group(1).strip()}, "Delete kar rahi hoon")
    m = re.search(r"\bzip\b.*\b(?:banao|create|make)\b", low)
    if m:
        src = re.search(r"^(.+?)\s+ka\s+zip", low)
        return _hit("zip_create", {"src": (src.group(1).strip() if src else "")}, "Zip bana rahi hoon")

    # ── network ──
    m = re.search(r"\bping\b\s+([\w.\-:]{3,60})", low)
    if m:
        return _hit("net_ping", {"host": m.group(1)}, f"{m.group(1)} ping kar rahi hoon")
    if re.search(r"\bwifi\b", low) and re.search(r"\b(band|off|disable|bujha)\b", low):
        return _hit("wifi_toggle", {"on": False}, "Wi-Fi band kar rahi hoon")
    if re.search(r"\bwifi\b", low) and re.search(r"\b(chalu|on|enable|jalao)\b", low):
        return _hit("wifi_toggle", {"on": True}, "Wi-Fi chalu kar rahi hoon")
    if re.search(r"\b(my ip|mera ip|ip address|network status|net info)\b", low):
        return _hit("net_info", {}, "Network dekh rahi hoon")
    if re.search(r"\bwifi\b", low) and re.search(r"\b(status|kaun|konsa|batao|name)\b", low):
        return _hit("wifi_status", {}, "Wi-Fi dekh rahi hoon")

    # ── system ──
    if re.search(r"\bbattery saver\b", low):
        on = bool(re.search(r"\b(chalu|on|enable|jalao)\b", low))
        return _hit("battery_saver", {"on": on}, f"Battery saver {'on' if on else 'off'}")
    if re.search(r"\b(battery|charging)\b", low):
        return _hit("system_info", {"what": "battery"}, "Battery dekh rahi hoon")
    if re.search(r"\b(ram|memory)\b", low):
        return _hit("system_info", {"what": "memory"}, "Memory dekh rahi hoon")
    if re.search(r"\b(disk|storage|drive|space)\b", low):
        return _hit("system_info", {"what": "disk"}, "Disk dekh rahi hoon")
    if re.search(r"\b(cpu|processor|load)\b", low) and re.search(r"\b(kya|kitna|status|batao|use)\b", low):
        return _hit("system_info", {"what": "cpu"}, "CPU dekh rahi hoon")
    if re.search(r"\b(system info|pc ki halat|computer status|health)\b", low):
        return _hit("system_info", {"what": "all"}, "System dekh rahi hoon")
    m = re.search(r"\b(?:kill|band karo|stop karo)\b\s+(?:the\s+)?(?:process\s+)?([\w.\- ]{2,40})", low)
    if m and re.search(r"\bprocess\b", low):
        return _hit("process_kill", {"target": m.group(1).strip()}, "Process band kar rahi hoon")
    if re.search(r"\b(processes|process list|kya chal raha)\b", low):
        return _hit("process_list", {}, "Processes dekh rahi hoon")
    if re.search(r"\bstartup\b", low):
        return _hit("startup_list", {}, "Startup list dekh rahi hoon")
    if re.search(r"\b(notification|notify)\b", low) and re.search(r"\b(bhejo|dikhao|show)\b", low):
        text = re.sub(r"^.*?\b(notification|notify)\b[:\s]*", "", said, flags=re.I).strip()
        return _hit("notify", {"text": text or "ELLA"}, "Notification bhej rahi hoon")

    # ── workflow ──
    m = re.search(r"\b(\d{1,3}|ek|do|teen|char|paanch|chhe|saat|aath|nau|das|pandrah|bees|tees)\b\s*"
                  r"(minute|minutes|min|hour|hours|hr|ghanta|ghante)\b", low)
    if m and re.search(r"\b(timer|remind|yaad|alarm)\b", low):
        n = _num(m.group(1), 5)
        secs = n * 3600 if m.group(2).startswith(("h", "ghant")) else n * 60
        return _hit("timer_set", {"seconds": secs, "text": "Reminder"},
                    f"{n} {'hour' if secs >= 3600 else 'minute'} ka timer")
    m = re.search(r"\btimer\b.*?(\d{1,3})\b", low)
    if m:
        n = int(m.group(1))
        return _hit("timer_set", {"seconds": n * 60, "text": "Timer"}, f"{n} minute ka timer")
    if re.search(r"\b(timers?)\b.*\b(batao|list|kya)\b", low):
        return _hit("timer_list", {}, "Timers dekh rahi hoon")
    m = re.search(r"\bnote\b.*\b(?:likho|save|rakho)\b[:\s]*(.+)$", low) \
        or re.search(r"^(?:save note|note down)[:\s]*(.+)$", low)
    if m:
        return _hit("note_save", {"text": m.group(1).strip()}, "Note save kar diya")
    if re.search(r"\bfocus (mode|karo|time)\b", low):
        mins = re.search(r"(\d{1,3})\s*(min|minute)", low)
        return _hit("focus_mode", {"minutes": int(mins.group(1)) if mins else 25},
                    "Focus mode chalu")

    # ── links and machine state ──
    m = re.search(r"\b(?:search|dhundo)\b.*\b(?:google|web|internet|online)\b", low) or \
        re.search(r"\bgoogle pe\b\s*(?:search)?\s*(.+)$", low)
    if m:
        q = re.sub(r"^(on |pe |se )", "", (m.group(1) or "").strip())
        q = re.sub(r"\s*(?:search|dhundo|karo|kar do)\s*$", "", q, flags=re.I).strip()
        q = re.sub(r"\s*(?:search|dhundo|karo|kar do)\s*$", "", q, flags=re.I).strip()
        if q:
            return _hit("web_search", {"q": q.rstrip(".!")}, "Web pe search kar rahi hoon")
    m = (re.search(r"^((?:https?://)?[\w\-]+(?:\.[\w\-]+)+\.?(?:/[\w\-?=&.%]*)?)$", low)
         or re.search(r"^((?:https?://)?[\w\-]+(?:\.[\w\-]+)+)\s+(?:kholo|open|khol do)$", low)
         or re.search(r"^(?:open|kholo)\s+((?:https?://)?[\w\-]+(?:\.[\w\-]+)+\.?(?:/[\w\-?=&.%]*)?)$", low))
    if m and "." in m.group(1) and not re.search(r"\.(exe|txt|py|js|json|md|pdf|png|jpg)$", m.group(1)):
        return _hit("open_url", {"url": m.group(1)}, "Link khol rahi hoon")
    if re.search(r"\buptime\b", low):
        return _hit("uptime", {}, "Uptime dekh rahi hoon")
    if re.search(r"\b(timer|cancel)\b", low) and re.search(r"\bcancel\b", low):
        return _hit("timer_cancel", {"id": ""}, "Timers cancel")
    if re.search(r"\b(temp|disk clean|cleanup)\b", low) and re.search(r"\b(clean|saaf|free)\b", low):
        return _hit("disk_cleanup", {}, "Temp saaf kar rahi hoon")
    if re.search(r"\bbluetooth\b", low):
        on = bool(re.search(r"\b(chalu|on|enable|jalao)\b", low))
        return _hit("bluetooth_toggle", {"on": on}, f"Bluetooth {'on' if on else 'off'}")
    if re.search(r"\bbattery saver\b", low):
        on = bool(re.search(r"\b(chalu|on|enable|jalao)\b", low))
        return _hit("battery_saver", {"on": on}, f"Battery saver {'on' if on else 'off'}")
    m = re.search(r"\bwallpaper\b.*\b(?:lagao|set|badlo|laga do)\b[:\s]*(.+)?$", low)
    if m:
        return _hit("wallpaper_set", {"path": (m.group(1) or "").strip()}, "Wallpaper laga rahi hoon")
    if re.search(r"\b(switch window|window switch|alt tab|window badlo)\b", low):
        return _hit("app_switch", {}, "Window badal diya")
    m = re.search(r"^(.{2,60}?)\s+(?:kitna bada|size)\b", low)
    if m:
        return _hit("file_size", {"path": m.group(1).strip()}, "Size dekh rahi hoon")

    # ── windows ──
    if re.search(r"\b(windows?)\b", low) and re.search(r"\b(list|batao|kitni|kaun)\b", low):
        return _hit("window_list", {}, "Windows dekh rahi hoon")
    m = re.search(r"\b(?:window\s+)?(.{2,40}?)\s+(?:ko\s+)?(maximize|bada kar|full screen)\b", low)
    if m:
        return _hit("window_state", {"state": "maximize", "title": m.group(1).strip()}, "Maximize kar diya")
    m = re.search(r"\b(?:window\s+)?(.{2,40}?)\s+(?:ko\s+)?(minimize|chhota kar)\b", low)
    if m:
        return _hit("window_state", {"state": "minimize", "title": m.group(1).strip()}, "Minimize kar diya")
    m = re.search(r"\b(.{2,40}?)\s+(?:ko\s+)?(?:window\s+)?(?:focus|saamne|front)\b", low)
    if m:
        return _hit("window_focus", {"title": m.group(1).strip()}, "Saamne la rahi hoon")
    if re.search(r"\b(left|bayen)\b.*\b(side|half|aadha)\b", low):
        return _hit("window_state", {"state": "left", "title": ""}, "Window left me")
    if re.search(r"\b(right|daayen)\b.*\b(side|half|aadha)\b", low):
        return _hit("window_state", {"state": "right", "title": ""}, "Window right me")

    # ── input ──
    m = re.search(r"^(?:type|likho|likh do|type karo)\b[:\s]+(.+)$", low)
    if m:
        return _hit("type_text", {"text": m.group(1).strip()}, "Type kar rahi hoon")
    m = re.search(r"\b((?:ctrl|control|alt|shift|win|cmd)(?:\s*\+\s*[\w]+){1,3})\b.*\b(dabao|press|maro)\b", low)
    if m:
        return _hit("hotkey", {"keys": m.group(1).replace(" ", "")}, "Keys dabaa rahi hoon")
    if re.search(r"\b(click|tap)\b.*\b(karo|kar do)?$", low) and len(low) < 40:
        btn = "right" if "right" in low else "left"
        return _hit("mouse_click", {"button": btn}, "Click kar diya")
    if re.search(r"\b(scroll)\b", low):
        up = bool(re.search(r"\b(up|upar|oopar)\b", low))
        return _hit("scroll", {"amount": -3 if up else 3}, "Scroll kar diya")

    # ── apps (last: the verb "kholo" is shared with files) ──
    m = re.search(r"^(?:open|kholo|khol do|launch|chalao)\s+(.{2,40})$", low)
    if m and not re.search(r"\b(file|folder|fayl)\b", m.group(1)):
        name = m.group(1).strip()
        if name.lower() in _FOLDERS:
            return _hit("folder_open", {"path": _folder(name.lower())}, f"{name} khol rahi hoon")
        if any(w in name for w in _APP_WORDS):
            return _hit("app_open", {"name": name}, f"{name} khol rahi hoon")
        if re.match(r"^[\w.\- ]+$", name) and len(name) <= 24:
            return _hit("app_open", {"name": name}, f"{name} khol rahi hoon")
    m = re.search(r"^([\w ]{2,24}?)\s+(?:kholo|khol do|open karo|chalao)$", low)
    if m:
        name = m.group(1).strip()
        if name in _FOLDERS or name in ("downloads", "desktop", "documents", "pictures"):
            return _hit("folder_open", {"path": _folder(name)}, f"{name} khol rahi hoon")
        return _hit("app_open", {"name": name}, f"{name} khol rahi hoon")
    m = re.search(r"^([\w ]{2,24}?)\s+(?:band karo|close karo|quit karo|band kar do)$", low)
    if m:
        return _hit("app_close", {"name": m.group(1).strip()}, "Band kar rahi hoon")
    m = re.search(r"^(?:downloads|desktop|documents|pictures|music|videos)\s*(?:kholo|open)?$", low)
    if m:
        return _hit("folder_open", {"path": _folder(m.group(1))}, "Folder khol rahi hoon")

    return None


def describe(hit: dict[str, Any] | None) -> str:
    if not hit:
        return ""
    return f"{hit['label']} — {hit['spoken']}"
