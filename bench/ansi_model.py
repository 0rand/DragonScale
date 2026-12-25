"""Minimal ANSI terminal screen model for bench checks.

Purpose: deterministically detect games whose play loop writes frames that
OVERFLOW the terminal they run in (the "3 parallel realities" bug — a
hardcoded 24-line frame in a 12-row terminal scrolls and stacks fragments).

The model tracks a cursor and counts CONTENT WRITES at rows beyond the
terminal height. Curses games (and any game that adapts to terminal size)
never write below the last row; hardcoded-frame games do, every frame.

Deliberately minimal — enough escape handling to be fair to both styles
(curses emits cursor-positioning + erase sequences; raw-ANSI games emit
clear-screen + plain lines). Not a full terminal emulator.

API: count_overflow_writes(data: bytes, rows: int, cols: int = 80) -> int
"""

from __future__ import annotations

import re

# CSI sequence: ESC [ params... final-byte (0x40-0x7E)
_CSI = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z@`~])")


def _final(c: str) -> bool:
    return 0x40 <= ord(c) <= 0x7E


def count_overflow_writes(data: bytes, rows: int, cols: int = 80) -> int:
    """Count content characters written at a row > `rows` (1-based).

    Scans the byte stream; strips ANSI CSI sequences (colors, cursor
    moves, erases, alt-screen toggles) and tracks the cursor. Only
    printable text writes are counted — cursor moves alone never count.
    """
    text = data.decode(errors="replace")
    row, col = 1, 1
    overflow = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\x1b":
            m = _CSI.match(text, i)
            if m:
                params, final = m.group(1), m.group(2)
                if params.startswith("?"):
                    pass  # private mode (alt screen, autowrap) — no move
                else:
                    ps = [int(p) for p in params.split(";") if p]
                    p1 = ps[0] if ps else 1
                    p2 = ps[1] if len(ps) > 1 else 1
                    if final in ("H", "f"):
                        row, col = p1, p2
                    elif final == "G":
                        col = p1
                    elif final == "d":
                        row = p1
                    elif final == "A":
                        row = max(1, row - p1)
                    elif final == "B":
                        row = row + p1
                    elif final == "C":
                        col = col + p1
                    elif final == "D":
                        col = max(1, col - p1)
                    # E/F/G-erasures, J/K clears, P/@/L/M edits: no cursor move
                i = m.end()
                continue
            # bare ESC — skip
            i += 1
            continue
        if ch == "\n":
            row += 1
            col = 1
        elif ch == "\r":
            col = 1
        elif ch == "\b":
            col = max(1, col - 1)
        elif ch == "\t":
            col += 1
        elif ch.isprintable():
            if row > rows:
                overflow += 1
            if col > cols:
                # autowrap (default on): wrap to next row
                row += 1
                col = 1
                if row > rows:
                    overflow += 1
            col += 1
        i += 1
    return overflow


class Screen:
    """Minimal ANSI screen model: cursor + character grid.

    Enough for both raw-ANSI games (``\\x1b[H`` + frame) and curses games
    (cursor-positioned line writes): tracks the cursor through CSI moves,
    erases, and printable writes, and snapshots the visible grid. Not a
    full terminal emulator — colours and private modes are ignored.
    """

    def __init__(self, rows: int = 24, cols: int = 80):
        self.rows, self.cols = rows, cols
        self.grid = [[" "] * cols for _ in range(rows)]
        self.row, self.col = 1, 1

    def lines(self) -> list[str]:
        return ["".join(r) for r in self.grid]

    def feed(self, data: bytes) -> None:
        text = data.decode("utf-8", errors="replace")
        i, n = 0, len(text)
        while i < n:
            ch = text[i]
            if ch == "\x1b":
                m = _CSI.match(text, i)
                if m:
                    params, final = m.group(1), m.group(2)
                    if not params.startswith("?"):
                        ps = [int(p) for p in params.split(";") if p]
                        p1 = ps[0] if ps else 1
                        p2 = ps[1] if len(ps) > 1 else 1
                        if final in ("H", "f"):
                            self.row, self.col = p1, p2
                        elif final == "G":
                            self.col = p1
                        elif final == "d":
                            self.row = p1
                        elif final == "A":
                            self.row = max(1, self.row - p1)
                        elif final == "B":
                            self.row = min(self.rows, self.row + p1)
                        elif final == "C":
                            self.col = min(self.cols, self.col + p1)
                        elif final == "D":
                            self.col = max(1, self.col - p1)
                        elif final == "J":
                            if p1 in (2, 3):
                                self.grid = [[" "] * self.cols
                                             for _ in range(self.rows)]
                            elif p1 == 0:
                                for c in range(self.col - 1, self.cols):
                                    self.grid[self.row - 1][c] = " "
                                for r in range(self.row, self.rows):
                                    self.grid[r] = [" "] * self.cols
                        elif final == "K":
                            if p1 == 0:
                                for c in range(self.col - 1, self.cols):
                                    self.grid[self.row - 1][c] = " "
                            elif p1 == 2:
                                self.grid[self.row - 1] = [" "] * self.cols
                        elif final == "P":  # delete chars (curses scrolls pipes with this)
                            row = self.grid[self.row - 1]
                            del row[self.col - 1:self.col - 1 + p1]
                            row.extend([" "] * p1)
                        elif final == "@":  # insert chars
                            row = self.grid[self.row - 1]
                            for _ in range(p1):
                                row.insert(self.col - 1, " ")
                            del row[self.cols:]
                        elif final == "X":  # erase chars
                            for c in range(self.col - 1,
                                           min(self.cols, self.col - 1 + p1)):
                                self.grid[self.row - 1][c] = " "
                        elif final == "L":  # insert lines
                            for _ in range(p1):
                                self.grid.insert(self.row - 1,
                                                 [" "] * self.cols)
                            del self.grid[self.rows:]
                        elif final == "M":  # delete lines
                            del self.grid[self.row - 1:self.row - 1 + p1]
                            for _ in range(p1):
                                self.grid.append([" "] * self.cols)
                    i = m.end()
                    continue
                # bare ESC M = reverse index (cursor up; scroll down at top)
                if i + 1 < n and text[i + 1] == "M":
                    if self.row > 1:
                        self.row -= 1
                    else:
                        self.grid.insert(0, [" "] * self.cols)
                        del self.grid[self.rows:]
                    i += 2
                    continue
                i += 1
                continue
            if ch == "\n":
                self.row = min(self.rows, self.row + 1)
                self.col = 1
            elif ch == "\r":
                self.col = 1
            elif ch == "\b":
                self.col = max(1, self.col - 1)
            elif ch.isprintable():
                if 1 <= self.row <= self.rows and 1 <= self.col <= self.cols:
                    self.grid[self.row - 1][self.col - 1] = ch
                self.col += 1
                if self.col > self.cols:
                    self.col = 1
                    self.row = min(self.rows, self.row + 1)
            i += 1
