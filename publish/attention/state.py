"""把官方公告、自己算的款次、營業日曆放在一起，判斷每檔累計到哪裡。"""
from __future__ import annotations

import bisect
import collections
import csv
from datetime import date, timedelta
from pathlib import Path

import load as L
import rules as RU
from calc import Calc

NEW_RULE = "2026-08-10"


class Book:
    def __init__(self, root: Path, start: str = "", calc: bool = True, calc_from: str = "2026-01-02", asof: str = ""):
        """calc_from：自己算款次從哪天開始讀日 K（第二款要 90 天、量要 60 天，再往前留一段）
        asof：只用這天以前的資料（重建當天會看到的結果）"""
        root = Path(root)
        shut = set((root / "market" / "closed.txt").read_text().split())
        cal = [r["date"] for r in csv.DictReader(open(root / "public" / "twii.csv")) if r["date"] >= (start or "2013-10-01")]
        self.notices = [r for r in L.rows(root, "notice") if L.STOCK.fullmatch(r["code"])]
        self.disposals = [r for r in L.rows(root, "disposal") if L.STOCK.fullmatch(r["code"])]
        if asof:
            self.notices = [r for r in self.notices if r["date"] <= asof]
            self.disposals = [r for r in self.disposals if r["announced"] <= asof]
        last = max(L.files(root, "ohlcv", cal[-5] if not asof else "2014", asof or "9999"))      # 以有日 K 的最後一天為準
        self.days = sorted({d for d in cal if d not in shut and d <= last} | {last})
        self.ix = {d: i for i, d in enumerate(self.days)}
        self.holidays = set()
        h = root / "attention" / "holidays.csv"
        if h.exists():
            self.holidays = {r["date"] for r in csv.DictReader(open(h, encoding="utf-8"))}
        self.marks = collections.defaultdict(dict)          # 代號 → {日序: 款次集合}（官方）
        self.market, self.name, self._on = {}, {}, collections.defaultdict(dict)
        for r in self.notices:
            i = self.ix.get(r["date"])
            if i is None:
                continue
            s = {int(x) for x in r["clauses"].split("/")}
            self.marks[r["code"]][i] = s
            self._on[(r["market"], i)][r["code"]] = s
            self.market[r["code"]], self.name[r["code"]] = r["market"], r["name"]
        self.first_ok = self.days[min(self.ix.get(min(r["date"] for r in self.notices), 0) + 35, len(self.days) - 1)]
        self.disp = collections.defaultdict(list)
        for r in sorted(self.disposals, key=lambda r: r["announced"]):
            self.disp[r["code"]].append(r)
        self.halts = collections.defaultdict(set)           # 停牌日（不算營業日）
        self.ms, self.mine = {}, {}
        if calc:
            self.ms = L.load(root, calc_from, asof or "9999")
            for m, M in self.ms.items():
                for c in M.halt.columns[M.halt.any()]:
                    self.halts[c] = {self.ix[d] for d in M.halt.index[M.halt[c]] if d in self.ix}
                self.mine[m] = self._calc(M)

    # ---------------------------------------------------------------- 自己算款次
    def _calc(self, M):
        import pandas as pd
        k = Calc(M)
        M.calc = k
        had1 = pd.DataFrame(False, index=M.days, columns=M.codes)
        had13 = had1.copy()
        for c, mk in self.marks.items():
            if c in had1.columns:
                for i, s in mk.items():
                    d = self.days[i]
                    if d in had1.index:
                        if 1 in s:
                            had1.at[d, c] = True
                        if 13 in s:
                            had13.at[d, c] = True
        c1 = k.c1()
        h1 = (had1 | c1).astype(int).rolling(30, min_periods=1).max().astype(bool)
        M.had1 = h1
        h13 = had13.astype(int).shift(1, fill_value=0).rolling(5, min_periods=1).max().astype(bool)
        sure6, may6 = k.c6()
        tab = {1: c1, 2: k.c2(h1), 3: k.c3(), 4: k.c4(), 6: sure6, -6: may6, 13: k.c13(h13)}
        out = collections.defaultdict(lambda: collections.defaultdict(set))
        for n, df in tab.items():
            s = df.fillna(False).astype(bool)
            for d, c in s.stack()[lambda x: x].index:
                if d in self.ix:
                    out[self.ix[d]][c].add(n)
        return {i: dict(v) for i, v in out.items()}

    # ---------------------------------------------------------------- 累計
    def on(self, market: str, i: int) -> dict:
        return self._on.get((market, i), {})

    def window(self, code: str, i: int, today: set | None = None, n: int = 30) -> list[set]:
        """到第 i 天為止最近 n 個營業日的款次（舊→新）。
        最近一次處置「公告日（含）以前」的不算——用 2014 起全部官方公告驗證過：
        處置期間內新的注意公告照樣累計（所以會有「處置中又被處置」）。"""
        cut = -1
        for r in self.disp.get(code, ()):
            if r["announced"] < self.days[i]:
                cut = max(cut, bisect.bisect_right(self.days, r["announced"]) - 1)
        mk, halt = self.marks.get(code, {}), self.halts.get(code, ())
        out, j = [], i
        while len(out) < n and j >= 0:
            if j not in halt or j in mk:
                s = today if (j == i and today is not None) else mk.get(j, set())
                out.append(set() if j <= cut else s)
            j -= 1
        return out[::-1]

    def nth(self, code: str, i: int) -> int:
        """最近 30 個營業日內公告過處置 → 2（第二次以上）"""
        lo = self.days[max(0, i - 29)]
        return 2 if any(lo <= r["announced"] < self.days[i] for r in self.disp.get(code, ())) else 1

    def disposal_on(self, code: str, i: int, today: set | None = None) -> dict | None:
        w = self.window(code, i, today)
        h = RU.hits(w)
        if not h:
            return None
        n = RU.length(h, w)
        if self.days[i] < NEW_RULE:
            n = {5: 10, 7: 12}[n]
        return {"std": h, "days": n, "nth": self.nth(code, i), "end": self.after(i, n)}

    # ---------------------------------------------------------------- 日曆
    def after(self, i: int, n: int) -> str | None:
        """第 i 天之後第 n 個營業日（超過已知日子就用平日扣休市日推）"""
        if i + n < len(self.days):
            return self.days[i + n]
        n -= len(self.days) - 1 - i
        d = date.fromisoformat(self.days[-1])
        while n:
            d += timedelta(days=1)
            if d.weekday() < 5 and f"{d}" not in self.holidays:
                n -= 1
        return f"{d}"

    def next_after(self, d: str) -> str:
        """d 之後的第一個營業日"""
        for x in self.days:
            if x > d:
                return x
        t = date.fromisoformat(d)
        while True:
            t += timedelta(days=1)
            if t.weekday() < 5 and f"{t}" not in self.holidays:
                return f"{t}"

    def real_end(self, r: dict) -> str:
        """處置實際結束日：公告的迄日遇臨時休市會順延，所以自己重數一次，取較晚者"""
        i = self.ix.get(r["announced"])
        n = int(r["days"] or 0)
        if i is None or not n or r["start"] < NEW_RULE:
            return r["end"]
        return max(r["end"], self.after(i, n))
