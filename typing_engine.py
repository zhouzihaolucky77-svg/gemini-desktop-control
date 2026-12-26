#!/usr/bin/env python3
"""Human-like Virtual IME & Adaptive Typing Cadence Engine for desktop-control v3.5.

Features:
- Automatic task nature detection ('chat', 'document', 'search', 'form', 'code', 'fast')
- Word-count + task-nature adaptive speed budget (never robotic-instant, never painfully slow)
- Real jieba word segmentation + pypinyin syllable composition + authentic homophone candidates
- Micro-human keystroke jitter, candidate-glance pause, and natural punctuation/paragraph pauses
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import tempfile
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

try:
    import jieba
    jieba.setLogLevel(60)  # silence jieba startup logs
except Exception:
    jieba = None

try:
    from pypinyin import lazy_pinyin
except Exception:
    lazy_pinyin = None


TASK_BADGES = {
    "chat": "聊天模式",
    "document": "文档写作",
    "search": "搜索输入",
    "form": "表单填写",
    "code": "代码输入",
    "fast": "极速输入",
}

_CACHE_FILE = os.path.join(tempfile.gettempdir(), "agy_desktop_shots", "ime_lexicon_v1.json")
_LEXICON: Optional[dict[str, list[str]]] = None

# Fallback common initials -> top characters when prefix is a single letter
_INITIAL_FALLBACK = {
    "a": ["啊", "爱", "安", "阿", "按"],
    "b": ["不", "把", "被", "吧", "本"],
    "c": ["从", "才", "出", "成", "次"],
    "d": ["的", "到", "地", "大", "对"],
    "e": ["而", "二", "儿", "恩", "饿"],
    "f": ["发", "分", "方", "放", "非"],
    "g": ["个", "给", "过", "高", "跟"],
    "h": ["好", "和", "会", "还", "很"],
    "j": ["就", "将", "家", "见", "进"],
    "k": ["看", "可", "开", "快", "空"],
    "l": ["了", "来", "里", "老", "两"],
    "m": ["没", "们", "吗", "明", "每"],
    "n": ["你", "那", "能", "年", "内"],
    "o": ["哦", "偶", "欧", "噢", "殴"],
    "p": ["平", "排", "旁", "跑", "片"],
    "q": ["去", "起", "前", "请", "全"],
    "r": ["人", "让", "日", "如", "然"],
    "s": ["是", "说", "上", "时", "生"],
    "t": ["他", "她", "天", "太", "同"],
    "w": ["我", "为", "无", "问", "完"],
    "x": ["想", "小", "下", "新", "行"],
    "y": ["一", "有", "也", "要", "用"],
    "z": ["在", "这", "中", "做", "真"],
}


def _load_lexicon() -> dict[str, list[str]]:
    """Load or build a compact pinyin -> common Chinese words/chars lexicon (~15ms cached)."""
    global _LEXICON
    if _LEXICON is not None:
        return _LEXICON

    try:
        if os.path.exists(_CACHE_FILE):
            with open(_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and len(data) > 2000:
                _LEXICON = data
                return _LEXICON
    except Exception:
        pass

    py_map: dict[str, list[str]] = {}
    if jieba is not None and lazy_pinyin is not None:
        try:
            dpath = jieba.get_dict_file().name
            words = []
            with open(dpath, "r", encoding="utf-8") as f:
                for line in f:
                    parts = line.strip().split()
                    if len(parts) >= 2:
                        w = parts[0]
                        if 1 <= len(w) <= 4 and all("\u4e00" <= c <= "\u9fff" for c in w):
                            try:
                                words.append((int(parts[1]), w))
                            except ValueError:
                                pass
            words.sort(reverse=True)
            top_phrases = [w for _, w in words if len(w) >= 2][:12000]
            top_chars = [w for _, w in words if len(w) == 1][:2500]
            for w in top_phrases:
                k = "".join(lazy_pinyin(w))
                lst = py_map.setdefault(k, [])
                if len(lst) < 5 and w not in lst:
                    lst.append(w)
            for c in top_chars:
                k = "".join(lazy_pinyin(c))
                lst = py_map.setdefault(k, [])
                if len(lst) < 6 and c not in lst:
                    lst.append(c)
            os.makedirs(os.path.dirname(_CACHE_FILE), exist_ok=True)
            tmp = f"{_CACHE_FILE}.{os.getpid()}.{id(py_map) & 0xFFFF:04x}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(py_map, f, ensure_ascii=False)
            os.replace(tmp, _CACHE_FILE)
        except Exception:
            pass

    _LEXICON = py_map
    return _LEXICON


def is_cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"


def detect_task_type(text: str, window_title: str = "", explicit: str = "auto") -> str:
    """Infer task nature from window title and text characteristics."""
    exp = (explicit or "auto").strip().lower()
    if exp in TASK_BADGES:
        return exp

    wt = (window_title or "").lower()
    stripped = text.strip()
    n = len(stripped)
    has_nl = "\n" in stripped

    # 1. Code / terminal / URL / filepath detection
    code_win_kw = ["visual studio", "vscode", "code", "pycharm", "idea", "cursor", "powershell",
                   "terminal", "终端", "cmd", "git bash", "sublime", "antigravity"]
    code_tokens = ["def ", "class ", "import ", "function ", "const ", "let ", "return ", "=>",
                   "http://", "https://", "://", "SELECT ", "npm ", "pip ", "git "]
    ascii_sym = sum(1 for c in stripped if c in "{}[]()<>=;:/\\|`$#@")
    cjk_cnt = sum(1 for c in stripped if is_cjk(c))
    if any(k in wt for k in code_win_kw):
        return "code"
    if any(tok in stripped for tok in code_tokens) or (n >= 10 and cjk_cnt == 0 and ascii_sym >= max(3, n * 0.14)):
        return "code"

    # 2. Chat apps
    chat_win_kw = ["微信", "wechat", "qq", "tim", "钉钉", "飞书", "telegram", "discord", "slack", "聊天", "消息"]
    if any(k in wt for k in chat_win_kw):
        return "chat"

    # 3. Search / browser address / short lookup
    search_win_kw = ["edge", "chrome", "firefox", "浏览器", "搜索", "search", "everything", "运行", "文件资源管理器"]
    if any(k in wt for k in search_win_kw) and not has_nl and n <= 28:
        return "search"

    # 4. Form / spreadsheet / structured short field
    form_win_kw = ["excel", "表格", "表单", "设置", "登录", "注册", "保存", "另存为"]
    if any(k in wt for k in form_win_kw) and not has_nl and n <= 40:
        return "form"

    # 5. Document editors
    doc_win_kw = ["记事本", "notepad", "word", "wps", "文字", "文档", "typora", "obsidian", "notion", "备忘录"]
    if any(k in wt for k in doc_win_kw):
        return "document"

    # 6. Content-based fallback
    if not has_nl and n <= 16 and not any(p in stripped for p in "。！？"):
        return "search" if cjk_cnt < n * 0.5 else "chat"
    if has_nl or n >= 32:
        return "document"
    return "chat"


@dataclass
class TypingProfile:
    task_type: str
    badge: str
    key_dt: float             # base delay per keystroke (sec)
    commit_pause: float       # pause glancing at candidate bar before Space commit
    post_commit_pause: float  # tiny pause after Space commit before next phrase
    comma_pause: float        # pause after ，、,;
    sentence_pause: float     # pause after 。！？.!?
    newline_pause: float      # pause after \n
    min_phrase: int           # min Chinese chars per IME composition
    max_phrase: int           # max Chinese chars per IME composition
    py_step: int              # pinyin letters added per visual tick (1 for short/medium, 2-3 for long)
    en_step: int              # ASCII chars added per tick for long text
    think_prob: float         # occasional micro-thinking hesitation probability


def build_profile(text: str, task_type: str, speed: float = 1.0) -> TypingProfile:
    """Compute a smooth, strictly monotonic adaptive pacing profile from task nature + word count."""
    n = max(1, len(text))
    spd = max(0.35, min(3.5, float(speed or 1.0)))
    cjk_ratio = sum(1 for c in text if is_cjk(c)) / n

    # Base parameters by task nature (crisp, natural fluent touch-typing ~7-10 cps: readable IME without sluggishness!)
    #                key_dt, commit, post,  comma, sent,  nl,    minP, maxP, think, max_budget
    presets = {
        "chat":     (0.032,  0.055,  0.025, 0.075, 0.12,  0.14,  2,    4,    0.02,  11.0),
        "document": (0.028,  0.050,  0.022, 0.070, 0.12,  0.14,  2,    4,    0.01,  12.0),
        "search":   (0.024,  0.045,  0.020, 0.050, 0.08,  0.10,  2,    5,    0.00,  7.0),
        "form":     (0.026,  0.045,  0.020, 0.055, 0.08,  0.10,  2,    5,    0.00,  8.0),
        "code":     (0.026,  0.035,  0.018, 0.040, 0.06,  0.09,  3,    6,    0.00,  10.0),
        "fast":     (0.012,  0.022,  0.012, 0.030, 0.045, 0.06,  4,    8,    0.00,  6.0),
    }
    key_dt, commit, post, comma, sent, nl, min_p, max_p, think, max_budget = presets.get(task_type, presets["document"])

    # English/code has ~1 keystroke/char vs Chinese ~3.1 pinyin letters/char:
    # keep ASCII typing crisp yet genuinely readable (not a 50 char/s blur)
    if cjk_ratio < 0.25 and task_type != "fast":
        key_dt = max(key_dt, 0.046 if task_type == "code" else 0.052)

    # Smooth monotonic sublinear time-scaling curve:
    # Short texts keep full natural cadence; longer texts smoothly accelerate into fluent touch-typing
    # without ever dipping backwards in total duration!
    if n <= 12:
        len_scale = 1.06
    elif n <= 45:
        len_scale = 1.00 - 0.14 * ((n - 12) / 33.0)
    elif n <= 140:
        len_scale = 0.86 - 0.24 * ((n - 45) / 95.0)
        max_p = min(9, max_p + 2)
    else:
        len_scale = max(0.34, 0.62 * math.pow(140.0 / n, 0.42))
        min_p = min(5, min_p + 1)
        max_p = min(11, max_p + 3)

    # Choose visual pinyin batch step smoothly so medium/long passages feel like crisp fluent touch-typing
    py_step = 1
    en_step = 1
    if n > 55:
        py_step = 2
        en_step = 2
    if n > 240:
        py_step = 3
        en_step = 3

    # Estimate raw ticks and enforce smooth upper time budget cap
    avg_keys_per_char = 3.15 * cjk_ratio + 1.0 * (1.0 - cjk_ratio)
    raw_ticks = max(1.0, (n * avg_keys_per_char) / py_step)
    est_key_dt = key_dt * len_scale * (1.0 + 0.48 * (py_step - 1))
    est_phrases = max(1.0, (n * cjk_ratio) / max(2.0, (min_p + max_p) * 0.5))
    est_total = raw_ticks * est_key_dt + est_phrases * (commit + post) * max(0.45, len_scale)

    cap_factor = 1.0
    if est_total > max_budget:
        cap_factor = max_budget / est_total
        think = 0.0

    eff_key_dt = max(0.011, (est_key_dt * cap_factor) / spd)
    pause_scale = max(0.32, (len_scale * cap_factor) / spd)

    return TypingProfile(
        task_type=task_type,
        badge=TASK_BADGES.get(task_type, "智能输入"),
        key_dt=eff_key_dt,
        commit_pause=max(0.032, commit * pause_scale),
        post_commit_pause=max(0.018, post * pause_scale),
        comma_pause=max(0.040, comma * pause_scale),
        sentence_pause=max(0.070, sent * pause_scale),
        newline_pause=max(0.085, nl * pause_scale),
        min_phrase=min_p,
        max_phrase=max_p,
        py_step=py_step,
        en_step=en_step,
        think_prob=think if n <= 180 else 0.0,
    )


def jitter(base: float, spread: float = 0.24) -> float:
    """Natural Gaussian-clamped human timing jitter."""
    val = base * random.gauss(1.0, spread * 0.6)
    return max(base * (1.0 - spread), min(base * (1.0 + spread * 1.25), val))


_ATTACH_PARTICLES = set("了的吗呢啦啊吧哦呀着过次地得个中上下来去里边")


def segment_text(text: str, min_phrase: int, max_phrase: int) -> list[tuple[str, str]]:
    """Split text into natural spoken/written units: ('zh', phrase), ('en', run), ('punct', ch), ('nl', '\\n').

    Avoids awkward 3+1 splits of 4-char idioms and prevents orphaned trailing particles ('了', '的', '吗'...).
    """
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    tokens: list[tuple[str, str]] = []

    pattern = re.compile(r"([\u4e00-\u9fff]+|\n|[A-Za-z0-9_@#./:\\+\-*=<>()\[\]{}'\"~`$%^& \t]+|.)")
    for m in pattern.finditer(norm):
        chunk = m.group(0)
        if not chunk:
            continue
        if chunk == "\n":
            tokens.append(("nl", "\n"))
        elif is_cjk(chunk[0]):
            if jieba is not None and len(chunk) > 2:
                words = jieba.lcut(chunk)
            else:
                words = [chunk]

            zh_groups: list[str] = []
            buf = ""
            for w in words:
                # Keep 4-char idioms/compounds intact instead of ugly 3+1 splits
                if len(w) == 4 and max_phrase <= 4:
                    if buf:
                        zh_groups.append(buf)
                        buf = ""
                    zh_groups.append(w)
                    continue
                if len(w) > max_phrase:
                    if buf:
                        zh_groups.append(buf)
                        buf = ""
                    for i in range(0, len(w), max_phrase):
                        zh_groups.append(w[i:i + max_phrase])
                    continue
                if buf and len(buf) + len(w) > max_phrase:
                    # Attach common single-char trailing particles ('柔和' + '了' -> '柔和了')
                    if len(w) == 1 and w in _ATTACH_PARTICLES and len(buf) <= max_phrase:
                        zh_groups.append(buf + w)
                        buf = ""
                    else:
                        zh_groups.append(buf)
                        buf = w
                else:
                    buf += w
                    if len(buf) >= max_phrase:
                        zh_groups.append(buf)
                        buf = ""
            if buf:
                # Avoid leaving a lone 1-char orphan at the end of a clause if we can absorb it cleanly
                if len(buf) == 1 and zh_groups and len(zh_groups[-1]) <= max_phrase:
                    zh_groups[-1] += buf
                else:
                    zh_groups.append(buf)

            for g in zh_groups:
                tokens.append(("zh", g))
        elif all(ord(c) < 128 for c in chunk) and any(c.isalnum() for c in chunk):
            # Keep ASCII/code runs together (or split long ones on spaces for nice IME display)
            if len(chunk) <= 24:
                tokens.append(("en", chunk))
            else:
                parts = re.findall(r"\S+\s*|\s+", chunk)
                buf = ""
                for p in parts:
                    if buf and len(buf) + len(p) > 20:
                        tokens.append(("en", buf))
                        buf = p
                    else:
                        buf += p
                if buf:
                    tokens.append(("en", buf))
        else:
            tokens.append(("punct", chunk))

    return tokens


def phrase_syllables(phrase: str) -> list[str]:
    """Convert a Chinese phrase to clean lowercase pinyin syllables (e.g. ['ni', 'hao'])."""
    if lazy_pinyin is not None:
        try:
            syls = lazy_pinyin(phrase)
            cleaned = [re.sub(r"[^a-z]", "", s.lower()) or "a" for s in syls]
            if len(cleaned) == len(phrase):
                return cleaned
        except Exception:
            pass
    return ["py" for _ in phrase]


def build_candidates(phrase: str, syls: list[str], typed_letters: int) -> tuple[str, list[str]]:
    """Build formatted pinyin display (e.g. \"chuang'k\") and up to 5 authentic IME candidates.

    Strictly respects real pinyin prefixes: e.g. typing 'c' shows '从 才 出', NOT '窗' (which needs 'ch').
    """
    lex = _load_lexicon()

    rem = typed_letters
    parts: list[str] = []
    full_syl_count = 0
    for s in syls:
        if rem <= 0:
            break
        if rem >= len(s):
            parts.append(s)
            rem -= len(s)
            full_syl_count += 1
        else:
            parts.append(s[:rem])
            rem = 0
            break

    display_py = "'".join(parts)
    raw_prefix = "".join(parts)
    total_len = sum(len(s) for s in syls)

    cands: list[str] = []

    def add_cand(w: str):
        if w and w not in cands and len(cands) < 5:
            cands.append(w)

    # 1. Exact lexicon matches for raw_prefix first (authentic real-IME behavior)
    if full_syl_count >= 1 and len(parts) >= 2:
        # Once 2nd syllable has started, real Sogou/MS Pinyin predicts the multi-char phrase
        if len(parts) >= len(syls) or typed_letters >= max(3, int(total_len * 0.55)):
            add_cand(phrase)
        else:
            add_cand(phrase[:len(parts)])
    elif full_syl_count >= 1:
        # First syllable completed (e.g. 'chuang') -> exact single-char/syllable match
        if len(phrase) == 1:
            add_cand(phrase)
        else:
            # Show real matches for first syllable, including phrase[0]
            for w in lex.get(syls[0], []):
                add_cand(w)
            add_cand(phrase[0])

    # 2. Exact match on full raw_prefix from lexicon
    for w in lex.get(raw_prefix, []):
        add_cand(w)

    # 3. Exact match on completed syllables so far
    if full_syl_count >= 1:
        comp_key = "".join(syls[:full_syl_count])
        for w in lex.get(comp_key, []):
            add_cand(w)

    # 4. Partial first syllable (e.g. 'c' or 'ch' or 'chu'): ONLY show words matching that true prefix
    if syls:
        first_s = syls[0]
        if raw_prefix and full_syl_count == 0:
            # If user has typed >= 2 letters of first syllable (e.g. 'ch', 'chu'), phrase[0] is a genuine match
            if len(raw_prefix) >= 2 and first_s.startswith(raw_prefix):
                # Prefer high-freq lexicon matches for raw_prefix first, then phrase[0]
                for w in lex.get(raw_prefix, []):
                    add_cand(w)
                add_cand(phrase[0])
            else:
                # Single initial letter (e.g. 'c'): show genuine initial-letter common chars, NEVER spoil 'ch' words early
                for w in _INITIAL_FALLBACK.get(raw_prefix[0], []):
                    add_cand(w)
        else:
            for w in lex.get(first_s, []):
                add_cand(w)
            add_cand(phrase[0])

    # 5. At final letter of the phrase, guarantee target phrase is #1
    if typed_letters >= total_len:
        if phrase in cands:
            cands.remove(phrase)
        cands.insert(0, phrase)
        cands = cands[:5]

    if not cands:
        cands = [phrase]

    return display_py, cands


def pause_for_punct(ch: str, profile: TypingProfile) -> float:
    if ch in "。！？.!?…":
        return jitter(profile.sentence_pause, 0.25)
    if ch in "，、,;：:；":
        return jitter(profile.comma_pause, 0.25)
    return jitter(profile.key_dt * 1.15, 0.22)
