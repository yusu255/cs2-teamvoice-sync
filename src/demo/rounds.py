"""Read playable round starts from a local Source 2 Demo."""

import json
from pathlib import Path

from src.sync.project import MAX_TICK

SOURCE2_HEADER = b"PBDEMS2\x00"


def is_source2_demo(path):
    path = Path(path)
    if not path.is_absolute() or str(path).startswith("\\\\") or path.suffix.casefold() != ".dem":
        return False
    try:
        with path.open("rb") as stream:
            return stream.read(len(SOURCE2_HEADER)) == SOURCE2_HEADER
    except OSError:
        return False


def round_ticks_from_events(rows):
    """Keep non-warmup starts, replacing an immediately restarted round."""
    candidates = []
    for row in rows:
        tick = row.get("tick")
        if type(tick) is int and 0 <= tick <= MAX_TICK and row.get("is_warmup_period") is not True:
            candidates.append((tick, row.get("total_rounds_played")))
    last_number = None
    ticks = []
    for tick, number in sorted(candidates, key=lambda item: item[0]):
        if ticks and tick == ticks[-1]:
            continue
        if ticks and type(number) is int and number >= 0 and number == last_number:
            ticks[-1] = tick
        else:
            ticks.append(tick)
        last_number = number
    if not ticks:
        raise ValueError("此 Demo 中没有可读取的正式回合起点。")
    return tuple(ticks)


def read_round_ticks(path):
    path = Path(path)
    if not is_source2_demo(path):
        raise ValueError("请选择本机可读取的 CS2 .dem 文件。")
    from demoparser2 import DemoParser

    rows = DemoParser(str(path)).parse_event(
        "round_start", other=["total_rounds_played", "is_warmup_period"],
    )
    return round_ticks_from_events(rows.to_dict("records"))


def write_round_index(source, destination):
    """Subprocess entry point so parser work and failures stay off the UI thread."""
    try:
        result = {"ticks": read_round_ticks(source)}
    except ImportError as error:
        result = {"error": "自动读取回合需要安装桌面版的 Demo 解析依赖。", "detail": str(error)}
    except BaseException as error:
        if isinstance(error, (KeyboardInterrupt, SystemExit)):
            raise
        result = {"error": "读取回合失败，可在高级设置中手动填写回合 Tick。", "detail": str(error)}
    Path(destination).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return 0 if "ticks" in result else 1
