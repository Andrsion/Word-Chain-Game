from __future__ import annotations

import asyncio
import argparse
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
import configparser
from dataclasses import dataclass
from datetime import datetime, timedelta
import os
import re
import sys
import threading
import time
from typing import Any, Callable

import httpx

DATAMUSE_API_URL = "https://api.datamuse.com/words"
FREE_DICT_API_URL = "https://api.dictionaryapi.dev/api/v2/entries/en/{word}"
CIBA_API_URL = "https://dict-mobile.iciba.com/interface/index.php"
CIBA_PARAMS = {
    "c": "word",
    "m": "getsuggest",
    "is_need_mean": "1",
    "client": "6",
    "nums": "10",
}
CONFIG_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG_PATH = os.path.join(CONFIG_DIR, "default.ini")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.ini")
DEFAULT_COUNTDOWN_SECONDS = 30
MIN_COUNTDOWN_SECONDS = 10
MAX_COUNTDOWN_SECONDS = 30
DEFAULT_MAX_ROUNDS = 0
DEFAULT_MIN_WORD_LEN = 1
DEFAULT_MAX_WORD_LEN = 30
DEFAULT_ENABLE_LOCAL_FALLBACK = True
DEFAULT_ALLOW_REPEAT = False
INVALID_WORD_BONUS_SECONDS = 5
API_PROBE_TIMEOUT_S = 0.8
API_REQUEST_TIMEOUT_S = 2.0


class AppConfig:
    def __init__(
        self,
        api_url: str = DATAMUSE_API_URL,
        countdown_seconds: int = DEFAULT_COUNTDOWN_SECONDS,
        max_rounds: int = DEFAULT_MAX_ROUNDS,
        min_word_len: int = DEFAULT_MIN_WORD_LEN,
        max_word_len: int = DEFAULT_MAX_WORD_LEN,
        enable_local_fallback: bool = DEFAULT_ENABLE_LOCAL_FALLBACK,
        allow_repeat: bool = DEFAULT_ALLOW_REPEAT,
    ):
        self.api_url = api_url
        self.countdown_seconds = countdown_seconds
        self.max_rounds = max_rounds
        self.min_word_len = min_word_len
        self.max_word_len = max_word_len
        self.enable_local_fallback = enable_local_fallback
        self.allow_repeat = allow_repeat

    def normalized(self) -> "AppConfig":
        api_url = str(self.api_url or "").strip()
        if not api_url.startswith("http"):
            api_url = DATAMUSE_API_URL

        countdown_seconds = int(self.countdown_seconds)
        countdown_seconds = max(MIN_COUNTDOWN_SECONDS, min(MAX_COUNTDOWN_SECONDS, countdown_seconds))

        max_rounds = int(self.max_rounds)
        if max_rounds < 0:
            max_rounds = 0

        min_word_len = int(self.min_word_len)
        max_word_len = int(self.max_word_len)
        min_word_len = max(1, min(30, min_word_len))
        max_word_len = max(1, min(30, max_word_len))
        if max_word_len < min_word_len:
            max_word_len = min_word_len

        enable_local_fallback = bool(self.enable_local_fallback)
        allow_repeat = bool(self.allow_repeat)
        return AppConfig(
            api_url=api_url,
            countdown_seconds=countdown_seconds,
            max_rounds=max_rounds,
            min_word_len=min_word_len,
            max_word_len=max_word_len,
            enable_local_fallback=enable_local_fallback,
            allow_repeat=allow_repeat,
        )


def _config_to_parser(cfg: AppConfig) -> configparser.ConfigParser:
    cfg = cfg.normalized()
    parser = configparser.ConfigParser()
    parser["api"] = {"url": cfg.api_url}
    parser["game"] = {
        "countdown_seconds": str(cfg.countdown_seconds),
        "max_rounds": str(cfg.max_rounds),
        "min_word_len": str(cfg.min_word_len),
        "max_word_len": str(cfg.max_word_len),
        "enable_local_fallback": "1" if cfg.enable_local_fallback else "0",
        "allow_repeat": "1" if cfg.allow_repeat else "0",
    }
    return parser


def _parser_to_config(parser: configparser.ConfigParser) -> AppConfig:
    api_url = parser.get("api", "url", fallback=DATAMUSE_API_URL)
    countdown_seconds = parser.getint("game", "countdown_seconds", fallback=DEFAULT_COUNTDOWN_SECONDS)
    max_rounds = parser.getint("game", "max_rounds", fallback=DEFAULT_MAX_ROUNDS)
    min_word_len = parser.getint("game", "min_word_len", fallback=DEFAULT_MIN_WORD_LEN)
    max_word_len = parser.getint("game", "max_word_len", fallback=DEFAULT_MAX_WORD_LEN)
    enable_local_fallback = parser.getboolean("game", "enable_local_fallback", fallback=DEFAULT_ENABLE_LOCAL_FALLBACK)
    allow_repeat = parser.getboolean("game", "allow_repeat", fallback=DEFAULT_ALLOW_REPEAT)
    return AppConfig(
        api_url=api_url,
        countdown_seconds=countdown_seconds,
        max_rounds=max_rounds,
        min_word_len=min_word_len,
        max_word_len=max_word_len,
        enable_local_fallback=enable_local_fallback,
        allow_repeat=allow_repeat,
    ).normalized()


def ensure_default_config_file():
    if os.path.exists(DEFAULT_CONFIG_PATH):
        return
    try:
        parser = _config_to_parser(AppConfig())
        with open(DEFAULT_CONFIG_PATH, "w", encoding="utf-8") as f:
            parser.write(f)
    except Exception:
        pass


def load_config() -> AppConfig:
    ensure_default_config_file()
    parser = configparser.ConfigParser()
    if os.path.exists(CONFIG_PATH):
        try:
            parser.read(CONFIG_PATH, encoding="utf-8")
            return _parser_to_config(parser)
        except Exception:
            pass
    if os.path.exists(DEFAULT_CONFIG_PATH):
        try:
            parser.read(DEFAULT_CONFIG_PATH, encoding="utf-8")
            return _parser_to_config(parser)
        except Exception:
            pass
    return AppConfig().normalized()


_CONFIG_LOCK = threading.Lock()


def save_config(cfg: AppConfig):
    parser = _config_to_parser(cfg)
    with _CONFIG_LOCK:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            parser.write(f)


LOCAL_WORD_FALLBACK = {
    "apple",
    "ant",
    "animal",
    "book",
    "ball",
    "bat",
    "cat",
    "car",
    "dog",
    "door",
    "elephant",
    "egg",
    "fish",
    "fire",
    "goat",
    "game",
    "house",
    "hello",
    "jump",
    "kite",
    "lion",
    "love",
    "moon",
    "man",
    "nice",
    "name",
    "orange",
    "open",
    "pen",
    "play",
    "queen",
    "quick",
    "red",
    "run",
    "sun",
    "see",
    "toy",
    "test",
    "umbrella",
    "use",
    "very",
    "visit",
    "water",
    "win",
    "yellow",
    "yes",
    "zoo",
}

WORD_CACHE_MAX_SIZE = 1000
CACHE_EXPIRY_HOURS = 24


class LRUCache:
    def __init__(self, max_size: int = WORD_CACHE_MAX_SIZE):
        self.max_size = max_size
        self.cache: OrderedDict[str, tuple[bool, datetime]] = OrderedDict()
        self._lock = threading.Lock()

    def clear(self):
        with self._lock:
            self.cache.clear()

    def get(self, key: str) -> bool | None:
        with self._lock:
            if key not in self.cache:
                return None

            self.cache.move_to_end(key)
            value, timestamp = self.cache[key]
            if datetime.now() - timestamp > timedelta(hours=CACHE_EXPIRY_HOURS):
                del self.cache[key]
                return None
            return value

    def put(self, key: str, value: bool):
        with self._lock:
            if key in self.cache:
                self.cache[key] = (value, datetime.now())
                self.cache.move_to_end(key)
                return

            if len(self.cache) >= self.max_size:
                self.cache.popitem(last=False)
            self.cache[key] = (value, datetime.now())


word_cache = LRUCache()


def sanitize_word(word: str) -> str:
    return re.sub(r"[^a-zA-Z]", "", str(word).strip()).lower()


def get_last_letter(word: str) -> str:
    cleaned = sanitize_word(word)
    return cleaned[-1] if cleaned else ""


def get_first_letter(word: str) -> str:
    cleaned = sanitize_word(word)
    return cleaned[0] if cleaned else ""


def _datamuse_words(
    params: dict[str, Any],
    *,
    api_url: str = DATAMUSE_API_URL,
    timeout_s: float = API_REQUEST_TIMEOUT_S,
) -> list[dict[str, Any]]:
    with httpx.Client(timeout=httpx.Timeout(timeout_s)) as client:
        response = client.get(api_url, params=params)
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, list) else []


def _free_dict_lookup(word: str, *, timeout_s: float = API_REQUEST_TIMEOUT_S) -> bool | None:
    url = FREE_DICT_API_URL.format(word=sanitize_word(word))
    with httpx.Client(timeout=httpx.Timeout(timeout_s)) as client:
        response = client.get(url)
        if response.status_code == 200:
            return True
        if response.status_code == 404:
            return False
        return None


def _ciba_getsuggest(prefix: str, *, timeout_s: float = API_REQUEST_TIMEOUT_S) -> list[str]:
    params = dict(CIBA_PARAMS)
    params["word"] = str(prefix or "")
    with httpx.Client(timeout=httpx.Timeout(timeout_s)) as client:
        response = client.get(CIBA_API_URL, params=params)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            return []
        if int(data.get("status") or 0) != 1:
            return []
        message = data.get("message")
        if not isinstance(message, list):
            return []
        words: list[str] = []
        for item in message:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key", "")).strip().lower()
            if key.isalpha():
                words.append(key)
        return words


_API_PREFERENCE_LOCK = threading.Lock()
_API_PREFERENCE: list[str] | None = None


def _probe_datamuse(datamuse_url: str) -> None:
    _datamuse_words({"sp": "hello", "max": 1}, api_url=datamuse_url, timeout_s=API_PROBE_TIMEOUT_S)


def _probe_free_dict() -> None:
    _free_dict_lookup("hello", timeout_s=API_PROBE_TIMEOUT_S)


def _probe_ciba() -> None:
    _ciba_getsuggest("h", timeout_s=API_PROBE_TIMEOUT_S)


def init_api_preference(datamuse_url: str, *, force: bool = False) -> list[str]:
    global _API_PREFERENCE
    with _API_PREFERENCE_LOCK:
        if _API_PREFERENCE is not None and not force:
            return list(_API_PREFERENCE)

    probes: list[tuple[str, Callable[[], None]]] = [
        ("datamuse", lambda: _probe_datamuse(datamuse_url)),
        ("free_dict", _probe_free_dict),
        ("ciba", _probe_ciba),
    ]
    results: dict[str, float] = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        starts: dict[Any, float] = {}
        future_to_name = {}
        for name, fn in probes:
            future = pool.submit(fn)
            future_to_name[future] = name
            starts[future] = time.perf_counter()
        for future in as_completed(future_to_name):
            name = future_to_name[future]
            try:
                future.result()
                elapsed = time.perf_counter() - float(starts.get(future, time.perf_counter()))
                results[name] = max(0.0, float(elapsed))
            except Exception:
                results[name] = float("inf")

    ordered = sorted(results.keys(), key=lambda k: results.get(k, float("inf")))
    with _API_PREFERENCE_LOCK:
        _API_PREFERENCE = ordered
        return list(_API_PREFERENCE)


def fetch_suggestions_datamuse(prefix: str, *, api_url: str = DATAMUSE_API_URL) -> list[str]:
    try:
        data = _datamuse_words({"sp": f"{sanitize_word(prefix)}*", "max": 50}, api_url=api_url)
        words: list[str] = []
        for item in data:
            w = str(item.get("word", "")).strip().lower()
            if w.isalpha():
                words.append(w)
        return words
    except Exception:
        return []


def fetch_suggestions(prefix: str, *, api_url: str = DATAMUSE_API_URL) -> list[str]:
    clean_prefix = sanitize_word(prefix)
    if not clean_prefix:
        return []
    order = init_api_preference(api_url)
    for name in order:
        if name == "ciba":
            try:
                return _ciba_getsuggest(clean_prefix)
            except Exception:
                continue
        if name == "datamuse":
            words = fetch_suggestions_datamuse(clean_prefix, api_url=api_url)
            if words:
                return words
            continue
        if name == "free_dict":
            continue
    return fetch_suggestions_datamuse(clean_prefix, api_url=api_url)


def is_valid_english_word(
    word: str,
    *,
    api_url: str = DATAMUSE_API_URL,
    enable_local_fallback: bool = True,
) -> bool:
    clean_word = sanitize_word(word)
    if not clean_word:
        return False

    cached = word_cache.get(clean_word)
    if cached is not None:
        return cached

    order = init_api_preference(api_url)
    for name in order:
        if name == "free_dict":
            try:
                result = _free_dict_lookup(clean_word)
                if result is True:
                    word_cache.put(clean_word, True)
                    return True
                if result is False:
                    word_cache.put(clean_word, False)
                    return False
            except Exception:
                pass
            continue

        if name == "datamuse":
            try:
                data = _datamuse_words({"sp": clean_word, "max": 1}, api_url=api_url)
                if data and str(data[0].get("word", "")).strip().lower() == clean_word:
                    word_cache.put(clean_word, True)
                    return True
            except Exception:
                pass
            continue

        if name == "ciba":
            try:
                suggestions = _ciba_getsuggest(clean_word)
                if any(sanitize_word(w) == clean_word for w in suggestions):
                    word_cache.put(clean_word, True)
                    return True
            except Exception:
                pass
            continue

    if enable_local_fallback and clean_word in LOCAL_WORD_FALLBACK:
        word_cache.put(clean_word, True)
        return True

    word_cache.put(clean_word, False)
    return False


class SinglePlayerWordChainGame:
    def __init__(self, config: AppConfig | None = None):
        self.config = config.normalized() if config else AppConfig().normalized()
        self.used_words: set[str] = set()
        self.last_word: str | None = None

    def reset(self):
        self.used_words.clear()
        self.last_word = None

    def expected_letter(self) -> str | None:
        if not self.last_word:
            return None
        letter = get_last_letter(self.last_word)
        return letter or None

    def submit_word(self, word: str) -> tuple[bool, str]:
        clean_word = sanitize_word(word)
        if not clean_word:
            return False, "请输入有效的单词（仅包含字母）"

        if not clean_word.isalpha():
            return False, "单词只能包含字母"

        cfg = self.config.normalized()
        if len(clean_word) < cfg.min_word_len:
            return False, f"单词长度不得小于 {cfg.min_word_len}"
        if len(clean_word) > cfg.max_word_len:
            return False, f"单词长度不得大于 {cfg.max_word_len}"

        expected = self.expected_letter()
        if expected is not None:
            actual = get_first_letter(clean_word)
            if actual != expected:
                return False, f"必须以字母 '{expected}' 开头！你输入了 '{actual}'"

        if not cfg.allow_repeat and clean_word in self.used_words:
            return False, f"单词 '{clean_word}' 已经使用过了，请换一个"

        if not is_valid_english_word(clean_word, api_url=cfg.api_url, enable_local_fallback=cfg.enable_local_fallback):
            return False, f"'{clean_word}' 不是一个有效的英文单词"

        self.used_words.add(clean_word)
        self.last_word = clean_word
        next_letter = get_last_letter(clean_word)
        return True, f"✓ 接龙成功！下一个单词需以 '{next_letter}' 开头"


@dataclass
class UIRefs:
    status: Any | None = None
    timer: Any | None = None
    score: Any | None = None
    hint: Any | None = None
    history_scroll: Any | None = None
    history_column: Any | None = None
    word_input: Any | None = None
    btn_submit: Any | None = None
    btn_hint: Any | None = None
    btn_restart: Any | None = None
    btn_settings: Any | None = None


class AppState:
    def __init__(self, config: AppConfig | None = None, time_fn: Callable[[], float] = time.perf_counter):
        self.config = (config or load_config()).normalized()
        self.game = SinglePlayerWordChainGame(self.config)
        self.round_count = 0
        self.score = 0
        self.current_round_hint_words: set[str] = set()
        self.history: list[str] = []

        self.game_over = False
        self.validating = False
        self.time_fn = time_fn
        self.round_seconds = float(self.config.countdown_seconds)
        self.round_started_at = self.time_fn()
        self.paused_at: float | None = None
        self.paused_total = 0.0
        self.invalid_bonus_used = False

        self.ui = UIRefs()

    def reset(self):
        self.game.reset()
        self.round_count = 0
        self.score = 0
        self.current_round_hint_words.clear()
        self.history.clear()
        self.game_over = False
        self.validating = False
        self.start_round(float(self.config.countdown_seconds))

    def start_round(self, seconds: float):
        self.round_seconds = float(seconds)
        self.round_started_at = self.time_fn()
        self.paused_at = None
        self.paused_total = 0.0
        self.invalid_bonus_used = False
        self.current_round_hint_words.clear()

    def pause_timer(self):
        if self.paused_at is None:
            self.paused_at = self.time_fn()

    def resume_timer(self):
        if self.paused_at is not None:
            self.paused_total += self.time_fn() - self.paused_at
            self.paused_at = None

    def get_remaining(self) -> float:
        if self.paused_at is not None:
            elapsed = self.paused_at - self.round_started_at - self.paused_total
        else:
            elapsed = self.time_fn() - self.round_started_at - self.paused_total
        return max(0.0, self.round_seconds - elapsed)

    def grant_invalid_word_bonus_time(self) -> bool:
        if self.invalid_bonus_used:
            return False
        self.round_seconds += float(INVALID_WORD_BONUS_SECONDS)
        self.invalid_bonus_used = True
        return True

    def scoring_enabled(self) -> bool:
        return not bool(self.config.allow_repeat)

    def set_current_round_hints(self, words: list[str]):
        self.current_round_hint_words = {sanitize_word(w) for w in words if sanitize_word(w)}

    def apply_config(self, cfg: AppConfig):
        self.config = cfg.normalized()
        self.game.config = self.config
        current_remaining = self.get_remaining()
        new_round = float(self.config.countdown_seconds)
        new_remaining = min(current_remaining, new_round)
        self.start_round(new_round)
        now = self.time_fn()
        self.round_started_at = now - (new_round - new_remaining)

    def expected_prompt(self) -> str:
        expected = self.game.expected_letter()
        if expected is None:
            return "请输入任意有效英文单词作为起始。"
        return f"请输入以 '{expected.upper()}' 开头的英文单词。"


_SESSION_LOCK = threading.Lock()
_SESSIONS: dict[str, AppState] = {}


def _format_score(state: AppState) -> str:
    if state.scoring_enabled():
        return f"积分：{state.score}"
    return "积分：—（允许重复时禁用）"


def _format_timer(state: AppState) -> str:
    return f"倒计时：{state.get_remaining():0.1f}s"


def _set_controls_enabled(state: AppState, enabled: bool):
    for element in [
        state.ui.word_input,
        state.ui.btn_submit,
        state.ui.btn_hint,
        state.ui.btn_restart,
        state.ui.btn_settings,
    ]:
        if element is None:
            continue
        try:
            element.enable() if enabled else element.disable()
        except Exception:
            pass


def _set_status(state: AppState, text: str):
    if state.ui.status is not None:
        state.ui.status.text = text


def _set_hint(state: AppState, text: str):
    if state.ui.hint is not None:
        state.ui.hint.text = text


def _refresh_score(state: AppState):
    if state.ui.score is not None:
        state.ui.score.text = _format_score(state)


def _refresh_timer(state: AppState):
    if state.ui.timer is not None:
        state.ui.timer.text = _format_timer(state)


def _clear_history(state: AppState):
    if state.ui.history_column is not None:
        try:
            state.ui.history_column.clear()
        except Exception:
            pass


def _append_history(state: AppState, line: str):
    state.history.append(line)
    if state.ui.history_column is not None:
        try:
            from nicegui import ui

            with state.ui.history_column:
                ui.label(line).classes("text-sm")
        except Exception:
            pass
    if state.ui.history_scroll is not None:
        try:
            state.ui.history_scroll.scroll_to(percent=1.1)
        except Exception:
            pass


def _focus_input(state: AppState):
    if state.ui.word_input is None:
        return
    try:
        from nicegui import ui

        ui.run_javascript(f"getElement({state.ui.word_input.id}).$refs.qRef.focus()")
    except Exception:
        pass


def _end_game(state: AppState, message: str):
    state.game_over = True
    state.validating = False
    _set_controls_enabled(state, False)
    _set_status(state, message)
    if state.ui.timer is not None:
        state.ui.timer.text = "倒计时：0.0s"


def _start_new_game_ui(state: AppState):
    state.reset()
    _clear_history(state)
    for line in state.history:
        _append_history(state, line)
    if state.ui.word_input is not None:
        state.ui.word_input.value = ""
    _set_hint(state, "")
    _refresh_score(state)
    _refresh_timer(state)
    if int(state.config.max_rounds) == 0:
        _set_status(state, f"游戏开始！无尽模式。{state.expected_prompt()}")
    else:
        _set_status(state, f"游戏开始！目标轮数：{state.config.max_rounds}。{state.expected_prompt()}")
    _set_controls_enabled(state, True)
    _focus_input(state)


def run_ui(
    *,
    native: bool,
    frameless: bool,
    window_size: tuple[int, int] = (520, 720),
    port: int | None = None,
    host: str | None = None,
):
    from nicegui import app, ui

    try:
        init_api_preference(load_config().normalized().api_url, force=True)
    except Exception:
        pass

    if native and frameless:
        app.native.window_args["easy_drag"] = True

    def get_state() -> AppState:
        client_id = ui.context.client.id
        with _SESSION_LOCK:
            state = _SESSIONS.get(client_id)
            if state is None:
                state = AppState()
                _SESSIONS[client_id] = state
            return state

    @ui.page("/")
    def index():
        state = get_state()

        ui.query(".nicegui-content").classes("py-0")
        with ui.column().classes("w-full h-screen"):
            if native:
                with ui.row().classes("w-full items-center justify-end px-2 py-1"):
                    btn_min = ui.button("-", color=None).props("flat dense")
                    btn_min.classes("text-base w-10")
                    btn_close = ui.button("×", color=None).props("flat dense")
                    btn_close.classes("text-base w-10 text-red-600 hover:text-red-700")

                    def minimize_window():
                        try:
                            app.native.main_window.minimize()
                        except Exception:
                            pass

                    def close_window():
                        try:
                            app.shutdown()
                        except Exception:
                            try:
                                app.native.main_window.destroy()
                            except Exception:
                                pass

                    btn_min.on("click", lambda: minimize_window())
                    btn_close.on("click", lambda: close_window())

            with ui.column().classes("w-full max-w-2xl mx-auto px-4 pb-4 gap-2"):
                state.ui.status = ui.label("")
                state.ui.timer = ui.label("")
                state.ui.score = ui.label("")
                state.ui.hint = ui.label("")

                ui.separator()

                state.ui.history_scroll = ui.scroll_area().classes("w-full h-80 border rounded")
                with state.ui.history_scroll:
                    state.ui.history_column = ui.column().classes("w-full gap-1")

                ui.separator()

                state.ui.word_input = ui.input(placeholder="输入英文单词后回车或点击提交").classes("w-full")

                with ui.row().classes("w-full justify-between"):
                    state.ui.btn_submit = ui.button("提交", color="primary")
                    state.ui.btn_hint = ui.button("提示")
                    state.ui.btn_restart = ui.button("重新开始")
                    state.ui.btn_settings = ui.button("设置")

        def update_api_warning(api_warn_label: Any, api_url: str):
            api_url = str(api_url or "").strip()
            if not api_url:
                api_warn_label.text = "API 不能为空，将使用默认 Datamuse API。"
                return
            if api_url != DATAMUSE_API_URL:
                api_warn_label.text = "提示：自行修改 API 可能导致程序错误或无法获取单词。"
                return
            api_warn_label.text = ""

        def open_settings():
            cfg = state.config.normalized()
            api_input.value = cfg.api_url
            countdown_slider.value = int(cfg.countdown_seconds)
            max_rounds_number.value = int(cfg.max_rounds)
            min_len_slider.value = int(cfg.min_word_len)
            max_len_slider.value = int(cfg.max_word_len)
            local_fallback_checkbox.value = bool(cfg.enable_local_fallback)
            allow_repeat_checkbox.value = bool(cfg.allow_repeat)
            update_api_warning(api_warn, api_input.value)
            settings_dialog.open()

        async def save_settings():
            api_url = str(api_input.value or "").strip()
            countdown_seconds = int(float(countdown_slider.value or DEFAULT_COUNTDOWN_SECONDS))
            max_rounds = int(float(max_rounds_number.value or 0))
            min_len = int(float(min_len_slider.value or DEFAULT_MIN_WORD_LEN))
            max_len = int(float(max_len_slider.value or DEFAULT_MAX_WORD_LEN))
            enable_local = bool(local_fallback_checkbox.value)
            allow_repeat = bool(allow_repeat_checkbox.value)

            cfg = AppConfig(
                api_url=api_url,
                countdown_seconds=countdown_seconds,
                max_rounds=max_rounds,
                min_word_len=min_len,
                max_word_len=max_len,
                enable_local_fallback=enable_local,
                allow_repeat=allow_repeat,
            ).normalized()
            try:
                save_config(cfg)
            except Exception as e:
                _set_status(state, f"保存设置失败：{e}")
                return

            word_cache.clear()
            state.apply_config(cfg)
            _refresh_score(state)
            _refresh_timer(state)
            try:
                await asyncio.to_thread(init_api_preference, cfg.api_url, force=True)
            except Exception:
                pass

            if (not state.game_over) and int(state.config.max_rounds) > 0 and state.round_count >= int(state.config.max_rounds):
                _end_game(state, f"完成 {state.round_count} 轮，恭喜获胜！")
            else:
                _set_status(state, "设置已保存。")
                _focus_input(state)

            settings_dialog.close()

        def restore_defaults():
            cfg = AppConfig().normalized()
            if os.path.exists(DEFAULT_CONFIG_PATH):
                parser = configparser.ConfigParser()
                try:
                    parser.read(DEFAULT_CONFIG_PATH, encoding="utf-8")
                    cfg = _parser_to_config(parser)
                except Exception:
                    cfg = AppConfig().normalized()
            api_input.value = cfg.api_url
            countdown_slider.value = int(cfg.countdown_seconds)
            max_rounds_number.value = int(cfg.max_rounds)
            min_len_slider.value = int(cfg.min_word_len)
            max_len_slider.value = int(cfg.max_word_len)
            local_fallback_checkbox.value = bool(cfg.enable_local_fallback)
            allow_repeat_checkbox.value = bool(cfg.allow_repeat)
            update_api_warning(api_warn, api_input.value)

        settings_dialog = ui.dialog()
        with settings_dialog:
            with ui.card().classes("w-[720px] max-w-[92vw]"):
                ui.label("设置").classes("text-lg")
                ui.label("自行修改 API 可能导致程序错误或无法获取单词。").classes("text-xs text-orange-700")
                api_warn = ui.label("").classes("text-xs text-orange-700")
                ui.separator()

                with ui.column().classes("w-full gap-3"):
                    api_input = ui.input("API", placeholder=DATAMUSE_API_URL).classes("w-full")
                    api_input.on(
                        "update:model-value",
                        lambda e: update_api_warning(
                            api_warn,
                            (e.args[0] if isinstance(getattr(e, "args", None), list) and e.args else e.args),
                        ),
                    )

                    countdown_slider = ui.slider(
                        min=MIN_COUNTDOWN_SECONDS,
                        max=MAX_COUNTDOWN_SECONDS,
                        value=int(state.config.countdown_seconds),
                    ).props("label")
                    max_rounds_number = ui.number("目标轮数(0=无尽)", value=int(state.config.max_rounds), min=0, format="%.0f")
                    min_len_slider = ui.slider(min=1, max=30, value=int(state.config.min_word_len)).props("label")
                    max_len_slider = ui.slider(min=1, max=30, value=int(state.config.max_word_len)).props("label")
                    local_fallback_checkbox = ui.checkbox("允许本地词库降级", value=bool(state.config.enable_local_fallback))
                    allow_repeat_checkbox = ui.checkbox("允许重复单词", value=bool(state.config.allow_repeat))

                ui.separator()
                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button("保存", color="primary", on_click=save_settings)
                    ui.button("恢复默认(default.ini)", on_click=restore_defaults)
                    ui.button("取消", on_click=settings_dialog.close)

        async def on_submit(_=None):
            if state.game_over or state.validating:
                return

            word = str(state.ui.word_input.value or "")
            if not word.strip():
                _set_status(state, "请输入一个单词。")
                _focus_input(state)
                return

            state.validating = True
            state.pause_timer()
            _set_controls_enabled(state, False)
            _set_status(state, "校验中…")

            try:
                ok, msg = await asyncio.to_thread(state.game.submit_word, word)
            except Exception as e:
                state.validating = False
                state.resume_timer()
                _set_controls_enabled(state, True)
                _set_status(state, f"系统错误：{e}")
                _focus_input(state)
                return

            state.validating = False
            if ok:
                state.round_count += 1
                played_word = sanitize_word(word)
                score_note = ""
                if state.scoring_enabled():
                    if played_word and played_word in state.current_round_hint_words:
                        score_note = "（提示词不计分）"
                    else:
                        state.score += 1
                        score_note = f"（积分+1：{state.score}）"
                _refresh_score(state)

                _append_history(state, f"你：{played_word}")
                state.ui.word_input.value = ""
                _set_hint(state, "")

                if int(state.config.max_rounds) > 0 and state.round_count >= int(state.config.max_rounds):
                    _end_game(state, f"完成 {state.round_count} 轮，恭喜获胜！")
                    return

                state.start_round(float(state.config.countdown_seconds))
                _refresh_timer(state)

                if int(state.config.max_rounds) == 0:
                    _set_status(state, f"第 {state.round_count} 轮成功。{msg}{score_note}  {state.expected_prompt()}")
                else:
                    _set_status(
                        state,
                        f"第 {state.round_count}/{state.config.max_rounds} 轮成功。{msg}{score_note}  {state.expected_prompt()}",
                    )
                _set_controls_enabled(state, True)
                _focus_input(state)
                return

            granted = state.grant_invalid_word_bonus_time()
            state.resume_timer()
            _refresh_timer(state)
            if granted:
                _set_status(state, msg + "（本轮已加时5秒，仅一次）")
            else:
                _set_status(state, msg)
            if not state.game_over:
                _set_controls_enabled(state, True)
                _focus_input(state)

        async def on_hint(_=None):
            if state.game_over or state.validating:
                return

            expected = state.game.expected_letter()
            if expected is None:
                _set_status(state, "当前为起始轮，无需提示。")
                _focus_input(state)
                return

            state.validating = True
            state.pause_timer()
            _set_controls_enabled(state, False)
            _set_status(state, "获取提示中…")

            try:
                suggestions = await asyncio.to_thread(fetch_suggestions, expected, api_url=state.config.api_url)
            except Exception as e:
                state.validating = False
                state.resume_timer()
                _set_controls_enabled(state, True)
                _set_status(state, f"系统错误：{e}")
                _focus_input(state)
                return

            state.validating = False
            expected_letter = expected
            suggestions = [w for w in suggestions if w and w.isalpha()]
            if state.config.allow_repeat:
                available = suggestions[:5]
            else:
                available = [w for w in suggestions if sanitize_word(w) not in state.game.used_words][:5]

            if available:
                _set_hint(state, "提示：" + "，".join(available))
                _set_status(state, f"提示已更新。{state.expected_prompt()}")
                state.set_current_round_hints(available)
            else:
                _set_hint(state, f"暂无以 '{expected_letter.upper()}' 开头的可用建议。")
                _set_status(state, state.expected_prompt())
                state.set_current_round_hints([])

            state.resume_timer()
            if not state.game_over:
                _set_controls_enabled(state, True)
                _focus_input(state)

        def on_restart():
            _start_new_game_ui(state)

        def tick():
            if state.game_over or state.validating:
                return
            remaining = state.get_remaining()
            if state.ui.timer is not None:
                state.ui.timer.text = f"倒计时：{remaining:0.1f}s"
            if remaining <= 0.0:
                allowed = int(round(state.round_seconds))
                _end_game(state, f"超出 {allowed} 秒未输入，游戏失败。")

        state.ui.btn_submit.on("click", on_submit)
        state.ui.btn_hint.on("click", on_hint)
        state.ui.btn_restart.on("click", lambda: on_restart())
        state.ui.btn_settings.on("click", lambda: open_settings())
        state.ui.word_input.on("keydown.enter", on_submit)

        ui.timer(0.1, tick)
        _start_new_game_ui(state)

    run_kwargs: dict[str, Any] = {
        "title": "Word Chain",
        "reload": False,
        "show": False,
    }
    if native:
        run_kwargs["native"] = True
        run_kwargs["frameless"] = frameless
        run_kwargs["window_size"] = window_size
    if port is not None:
        run_kwargs["port"] = int(port)
    if host is not None:
        run_kwargs["host"] = str(host)
    ui.run(**run_kwargs)


def _run_tests() -> int:
    import unittest

    class TestWordChainGame(unittest.TestCase):
        def setUp(self):
            self._orig_datamuse = globals()["_datamuse_words"]
            self._orig_free_dict = globals()["_free_dict_lookup"]
            self._orig_ciba_getsuggest = globals()["_ciba_getsuggest"]
            self._orig_api_pref = globals().get("_API_PREFERENCE")
            word_cache.clear()

            def _fake_datamuse(params: dict, *, api_url: str = DATAMUSE_API_URL, timeout_s: float = 5.0) -> list[dict]:
                sp = str(params.get("sp", ""))
                if sp.endswith("*"):
                    base = sp[:-1]
                    return [{"word": f"{base}alpha"}, {"word": f"{base}beta"}]
                return [{"word": sp}]

            globals()["_datamuse_words"] = _fake_datamuse
            globals()["_free_dict_lookup"] = lambda _word, *, timeout_s=API_REQUEST_TIMEOUT_S: None
            globals()["_ciba_getsuggest"] = lambda _prefix, *, timeout_s=API_REQUEST_TIMEOUT_S: []
            globals()["_API_PREFERENCE"] = ["datamuse", "free_dict", "ciba"]

        def tearDown(self):
            globals()["_datamuse_words"] = self._orig_datamuse
            globals()["_free_dict_lookup"] = self._orig_free_dict
            globals()["_ciba_getsuggest"] = self._orig_ciba_getsuggest
            globals()["_API_PREFERENCE"] = self._orig_api_pref
            word_cache.clear()

        def test_lru_cache_expiry_returns_none(self):
            cache = LRUCache(max_size=10)
            cache.put("apple", True)
            cache.cache["apple"] = (True, datetime.now() - timedelta(hours=CACHE_EXPIRY_HOURS + 1))
            self.assertIsNone(cache.get("apple"))
            self.assertNotIn("apple", cache.cache)

        def test_sanitize_word(self):
            self.assertEqual(sanitize_word("  Ap-ple! "), "apple")
            self.assertEqual(sanitize_word("123"), "")

        def test_submit_word_chain(self):
            game = SinglePlayerWordChainGame(config=AppConfig())
            ok, _ = game.submit_word("apple")
            self.assertTrue(ok)
            self.assertEqual(game.expected_letter(), "e")

            ok, _ = game.submit_word("egg")
            self.assertTrue(ok)
            self.assertEqual(game.expected_letter(), "g")

        def test_duplicate_word_rejected_when_letter_allows(self):
            game = SinglePlayerWordChainGame(config=AppConfig())
            ok, _ = game.submit_word("eye")
            self.assertTrue(ok)
            self.assertEqual(game.expected_letter(), "e")

            ok, msg = game.submit_word("eye")
            self.assertFalse(ok)
            self.assertIn("已经使用过", msg)

        def test_submit_word_first_letter_must_match(self):
            game = SinglePlayerWordChainGame(config=AppConfig())
            ok, _ = game.submit_word("apple")
            self.assertTrue(ok)

            ok, msg = game.submit_word("goat")
            self.assertFalse(ok)
            self.assertIn("必须以字母", msg)

        def test_is_valid_english_word_sanitizes_and_lowercases_cache_key(self):
            ok = is_valid_english_word("Ap-ple", api_url=DATAMUSE_API_URL)
            self.assertTrue(ok)
            self.assertIn("apple", word_cache.cache)

        def test_is_valid_english_word_fallback_uses_clean_word(self):
            orig = globals()["_datamuse_words"]

            def _raise(_params: dict, *, api_url: str = DATAMUSE_API_URL, timeout_s: float = 5.0):
                raise RuntimeError("offline")

            globals()["_datamuse_words"] = _raise
            try:
                ok = is_valid_english_word("Apple", api_url=DATAMUSE_API_URL, enable_local_fallback=True)
                self.assertTrue(ok)
                self.assertIn("apple", word_cache.cache)
            finally:
                globals()["_datamuse_words"] = orig

        def test_timer_pause_resume(self):
            t = 1000.0

            def now():
                return t

            s = AppState(config=AppConfig(), time_fn=now)
            s.start_round(20.0)
            self.assertAlmostEqual(s.get_remaining(), 20.0, places=6)

            t += 5.0
            self.assertAlmostEqual(s.get_remaining(), 15.0, places=6)

            s.pause_timer()
            t += 100.0
            self.assertAlmostEqual(s.get_remaining(), 15.0, places=6)

            s.resume_timer()
            t += 2.0
            self.assertAlmostEqual(s.get_remaining(), 13.0, places=6)

        def test_config_normalizes_countdown(self):
            cfg = AppConfig(countdown_seconds=1).normalized()
            self.assertEqual(cfg.countdown_seconds, MIN_COUNTDOWN_SECONDS)
            cfg = AppConfig(countdown_seconds=999).normalized()
            self.assertEqual(cfg.countdown_seconds, MAX_COUNTDOWN_SECONDS)

        def test_config_allows_endless_max_rounds_zero(self):
            cfg = AppConfig(max_rounds=0).normalized()
            self.assertEqual(cfg.max_rounds, 0)
            cfg = AppConfig(max_rounds=-10).normalized()
            self.assertEqual(cfg.max_rounds, 0)

        def test_word_length_restriction(self):
            cfg = AppConfig(min_word_len=3, max_word_len=3).normalized()
            game = SinglePlayerWordChainGame(config=cfg)
            ok, msg = game.submit_word("an")
            self.assertFalse(ok)
            self.assertIn("不得小于", msg)

        def test_allow_repeat(self):
            cfg = AppConfig(allow_repeat=True).normalized()
            game = SinglePlayerWordChainGame(config=cfg)
            ok, _ = game.submit_word("eye")
            self.assertTrue(ok)
            ok, _ = game.submit_word("eye")
            self.assertTrue(ok)

        def test_invalid_word_bonus_time_once_per_round(self):
            t = 1000.0

            def now():
                return t

            s = AppState(config=AppConfig(), time_fn=now)
            s.start_round(20.0)
            s.pause_timer()
            self.assertTrue(s.grant_invalid_word_bonus_time())
            self.assertAlmostEqual(s.round_seconds, 25.0, places=6)
            self.assertFalse(s.grant_invalid_word_bonus_time())

            s.start_round(20.0)
            self.assertTrue(s.grant_invalid_word_bonus_time())

        def test_scoring_rules_enabled_only_when_no_repeat(self):
            t = 1000.0

            def now():
                return t

            s = AppState(config=AppConfig(), time_fn=now)
            s.apply_config(AppConfig(allow_repeat=True))
            self.assertFalse(s.scoring_enabled())

            s.apply_config(AppConfig(allow_repeat=False))
            self.assertTrue(s.scoring_enabled())
            s.set_current_round_hints(["apple"])
            played = "apple"
            if s.scoring_enabled() and played not in s.current_round_hint_words:
                s.score += 1
            self.assertEqual(s.score, 0)

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestWordChainGame)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() else 1


def main():
    parser = argparse.ArgumentParser(description="单词接龙（NiceGUI）")
    parser.add_argument("--test", action="store_true", help="运行内置单元测试并退出")
    parser.add_argument("--browser", action="store_true", help="用浏览器打开页面（不使用原生 WebView 窗口）")
    parser.add_argument("--native", action="store_true", help="使用原生窗口模式（需要 pywebview）")
    parser.add_argument(
        "--frameless",
        default=True,
        action=argparse.BooleanOptionalAction,
        help="原生窗口是否无边框（默认开启）",
    )
    parser.add_argument("--width", type=int, default=520, help="窗口宽度（默认 520）")
    parser.add_argument("--height", type=int, default=720, help="窗口高度（默认 720）")
    parser.add_argument("--port", type=int, default=None, help="固定端口（默认自动）")
    args, _unknown = parser.parse_known_args()

    if args.test:
        raise SystemExit(_run_tests())

    in_headless_linux = bool(sys.platform.startswith("linux")) and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    )
    in_cloud = bool(os.environ.get("PORT") or os.environ.get("RENDER") or os.environ.get("RAILWAY_ENVIRONMENT"))
    default_native = False
    if args.native:
        native = True
    elif args.browser:
        native = False
    else:
        native = default_native

    if in_headless_linux and native:
        native = False

    if not native and args.port is None:
        try:
            args.port = int(os.environ.get("PORT") or "8080")
        except Exception:
            args.port = 8080

    run_ui(
        native=native,
        frameless=bool(args.frameless),
        window_size=(int(args.width), int(args.height)),
        port=args.port,
        host=("0.0.0.0" if not native else None),
    )


if __name__ == "__main__":
    main()

