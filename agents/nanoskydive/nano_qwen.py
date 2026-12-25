#!/usr/bin/env python3
"""Start NanoSkydive's nano.main() with one adapter-side setting: the coordinate grid.

NanoSkydive turns on its 0-1000 coordinate grid only for model names containing
"gemini" (nano.Model.__init__: self.grid = 'gemini' in self.name). Qwen/Qwen3.8-27B
answers on the same 0-1000 grid even when the prompt asks for pixels (probe on
2026-12-23: button centred at pixel 178,304 of a 1280x800 image -> "click 139 378").
With NANOSKYDIVE_GRID=1 this wrapper sets grid=True on every model after the
normal constructor runs, so the prompt says "0-1000 grid" and nano.parse() rescales
to pixels. No file of NanoSkydive is changed.
"""
import os
import sys

SRC = os.environ.get("NANOSKYDIVE_SRC", "/opt/data/deskbench/agents_src/NanoSkydive")
sys.path.insert(0, SRC)
import nano  # noqa: E402

if os.environ.get("NANOSKYDIVE_GRID") == "1":
    _init = nano.Model.__init__

    def _init_grid(self, *args, **kwargs):
        _init(self, *args, **kwargs)
        self.grid = True

    nano.Model.__init__ = _init_grid

if __name__ == "__main__":
    nano.HERE = SRC  # .env lookup and default runs/ stay where upstream expects them (we pass --out anyway)
    nano.main()
