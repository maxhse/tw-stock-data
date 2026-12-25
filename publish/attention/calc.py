"""從股價、成交量、本益比、當沖量自己算每檔每天達到哪幾款注意標準（不看官方公告）。

做得到：第一、二、三、四款、第六款（淨值比達同類 N 倍那種）、第十三款。
做不到：第五款（券商集中度）、第六款的券商／投資人集中度 → 第六款前三項都達標時標為「可能」。
第七款（券資比）115/8/10 以來一次都沒出現過、第八款只有 TDR → 不算。

已用官方公告原文的數字核對過的算法細節：
  - 累積漲跌幅＝每日漲跌幅（無條件捨去到小數兩位）相加，不是複利。
  - 起迄漲跌幅＝終點價加回期間內除權息 ÷ 起點價；「30 個營業日」含頭尾，起點是往前第 29 天。
  - 停牌日不算營業日（整段往前延）。
  - 「全體平均」上市＝上市股票簡單平均。上櫃公告的名單反推出來的平均比簡單平均高，
    用「簡單平均與市值加權平均各半」近似（推估值，只影響大盤 6 日漲跌很大時、差幅剛好在 20 點邊緣的股票）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from load import Market, trunc2
from rules import NEW2, R, RN


def _roll(df: pd.DataFrame, halt: pd.DataFrame, f) -> pd.DataFrame:
    """停牌日不算營業日：有停牌的欄位先拿掉停牌日再滾動"""
    out = f(df)
    for c in df.columns[halt.any()]:
        s = df[c][~halt[c]]
        out[c] = f(s.to_frame())[c].reindex(df.index)
    return out


class Rule:
    """一套門檻（R＝12/17 以前、RN＝12/18 起）下的平均、差幅"""
    def __init__(self, k: "Calc", r: dict):
        M = k.M
        self.r = r
        self.pe_ok = (M.pe > 0) & (M.pe < r["pe_max"])
        self.small = (M.shares * 10 < 8e7) if r["small"] else M.shares.isna() & False
        self.av, self.avi, self.useind = k._avg(k.cum, self.pe_ok)
        self.gap = k._gap(k.cum, self.av, self.avi, self.useind, self.small)


class Calc:
    def __init__(self, M: Market):
        self.M, self.R, self.RN = M, R[M.name], RN[M.name]
        self.ret = trunc2((M.close / M.ref - 1) * 100).where(~M.halt)
        # 沒有漲跌幅限制的日子（新掛牌前 5 日、減資恢復買賣）不納入
        self.ret = self.ret.where(self.ret.abs() <= 10.5)
        self.cum = _roll(self.ret, M.halt, lambda d: d.rolling(6, min_periods=6).sum())
        prev = M.close.shift(1)
        adj = (prev - M.ref).where(M.ref.notna(), 0).fillna(0)          # 除權息當天的價差
        self.add = M.close + adj.cumsum()                              # 加回除權息的價格（只用來算價差）
        self.gain = adj.cumsum()
        self.px6 = _roll(self.add, M.halt, lambda d: d - d.shift(5))
        self.ind = pd.Series({c: M.ind.get(c) for c in M.codes})
        self.cap = M.shares * M.close
        self.to = M.vol / M.shares * 100
        self.lots = M.vol / 1000
        self.after = np.asarray(M.close.index >= NEW2)[:, None]        # 115/12/18 起用 RN
        self.old, self.new = Rule(self, self.R), Rule(self, self.RN)
        self.v60 = _roll(self.lots, M.halt, lambda d: d.rolling(60, min_periods=20).mean())

    # ---- 平均與差幅
    def _avg(self, x: pd.DataFrame, pe_ok=None):
        def wm(v, w):
            return (v * w).sum(axis=1) / w.where(v.notna()).sum(axis=1)
        blend = self.M.name == "tpex"
        av = x.mean(axis=1)
        if blend:
            av = (av + wm(x, self.cap)) / 2
        g = x.T.groupby(self.ind).mean().T
        n = x.notna().T.groupby(self.ind).sum().T
        avi = pd.DataFrame({c: g[k] if isinstance(k, str) and k in g else np.nan for c, k in self.ind.items()}, index=x.index)
        cnt = pd.DataFrame({c: n[k] if isinstance(k, str) and k in n else 0 for c, k in self.ind.items()}, index=x.index)
        return av, avi, (cnt >= 5) & (self.new.pe_ok if pe_ok is None else pe_ok)

    def _gap(self, x, av, avi, useind, small):
        """與全體、同類的差幅取較小的一個（不比類股的只看全體；12/17 以前上櫃小型股兩者都不看）"""
        s = np.sign(x)
        gm = x.sub(av, axis=0) * s
        gi = (x - avi) * s
        g = gm.where(~useind, np.minimum(gm, gi))
        return g.where(~small, 999)

    def _sw(self, f):
        """f(門檻, Rule) 用舊、新兩套各算一次，依交易日取：12/17 以前舊制、12/18 起新制"""
        old, new = f(self.R, self.old), f(self.RN, self.new)
        return pd.DataFrame(np.where(self.after, new, old), index=new.index, columns=new.columns).astype(new.dtypes.iloc[0])

    # ---- 各款
    def c1(self):
        M = self.M
        a = self.cum.abs()

        def f(r, X):
            if "c1n" in r:                                           # 115/12/18 起：35%、差幅 30，刪掉價差那條
                ok = (a > r["c1n"]) & (X.gap >= r["c1n_gap"])
            else:
                ok = ((a > r["c1a"]) | ((a > r["c1b"]) & (self.px6.abs() >= r["c1_px"]))) & (X.gap >= r["c1_gap"])
            return ok & (M.close >= r["c1_min_close"]) & M.raw_close.notna()
        return self._sw(f)

    def base(self, th, X):
        return (self.cum.abs() > th) & (X.gap >= 20) & self.M.raw_close.notna()

    def span(self, n):
        """n 個營業日起迄漲跌幅（含頭尾）"""
        M = self.M
        f = _roll(M.close, M.halt, lambda d: d.shift(n - 1))
        g = _roll(self.gain, M.halt, lambda d: d.shift(n - 1))
        return (M.close + self.gain - g) / f * 100 - 100

    def c2(self, had1: pd.DataFrame | None = None):
        M = self.M
        day = np.sign(M.close - M.ref)
        xs = {n: self.span(n) for n in self.R["c2"]}

        def f(r, X):
            out = None
            for n, (th, gp) in r["c2"].items():
                x = xs[n]
                t = pd.DataFrame(th, index=x.index, columns=x.columns)
                if r["c2_low"]:
                    t = t.where(M.close >= 5, r["c2_low"][n])
                av, avi, ui = self._avg(x, X.pe_ok)
                hit = (x.abs() > t) & (self._gap(x, av, avi, ui, X.small) >= gp) & (np.sign(x) == day) & M.raw_close.notna()
                if had1 is not None:                  # 30 日內已因第一款公布：6 日漲跌幅要同方向、夠大才再列
                    lim, g2 = r["c2_ex1"]
                    weak = (self.cum.abs() <= lim) | (X.gap < g2) | (np.sign(self.cum) != np.sign(x))
                    hit &= ~(had1 & weak)
                out = hit if out is None else out | hit
            return out
        return self._sw(f)

    def c3(self):
        x = self.lots / self.v60

        def f(r, X):
            return (self.base(r["c3"], X) & (x >= r["c3_x"]) & (x.sub(x.mean(axis=1), axis=0) >= r["c3_xgap"])
                    & (self.to >= r["c3_to"]) & (self.lots >= r["c3_lots"]))
        return self._sw(f)

    def c4(self):
        def f(r, X):
            t = self.to >= r["c4_to"] if r["c4_to_ge"] else self.to > r["c4_to"]
            return self.base(r["c4"], X) & t & (self.to.sub(self.to.mean(axis=1), axis=0) >= r["c4_togap"])
        return self._sw(f)

    def c6(self):
        """回傳（淨值比達同類倍數→確定達標, 前三項達標但要看券商或投資人集中度→可能）"""
        M = self.M
        book = self.cap / M.pb
        eps = self.cap / M.pe
        avpb = self.cap.where(book.notna()).sum(axis=1) / book.sum(axis=1)
        avpe = self.cap.where(eps.notna()).sum(axis=1) / eps.sum(axis=1)
        cls = {}
        for k in self.ind.dropna().unique():
            cs = self.ind.index[self.ind == k]
            cls[k] = self.cap[cs].where(book[cs].notna()).sum(axis=1) / book[cs].sum(axis=1)
        ipb = pd.DataFrame({c: cls.get(k, np.nan) if isinstance(k, str) else np.nan for c, k in self.ind.items()}, index=M.pb.index)
        listed = M.pb.notna()

        def base(r, X=None):
            hipe = M.pe.isna() | ((M.pe >= r["pe_max"]) & M.pe.gt(2 * avpe, axis=0))
            return listed & hipe & (M.pb >= r["c6_pb"]) & M.pb.gt(2 * avpb, axis=0)

        def three(r, X):
            return base(r) & (self.to >= r["c6_to"]) & (self.lots >= r["c6_lots"])

        def sure(r, X):
            return three(r, X) & (M.pb >= r["c6_ind"] * ipb)
        s3, ss = self._sw(three), self._sw(sure)
        self.pb_base = base(self.RN)                  # build.py 算明天只差多少量用（明天一定是新制）
        self.ipb = ipb
        return ss, s3 & ~ss

    def c13(self, had13=None):
        M = self.M
        dt6 = M.dt.fillna(0).rolling(6).sum() / M.vol.rolling(6).sum() * 100
        d1 = M.dt / M.vol * 100

        def f(r, X):
            ok = (dt6 > 60) & (d1 > 60) & (self.to > r["c13_to"]) & (M.amt > r["c13_amt"]) & (M.dt / 1000 > r["c13_lots"])
            return ok.shift(1, fill_value=False)      # 用前一營業日的資料（門檻看今天是哪一制）
        ok = self._sw(f)
        if had13 is not None:                         # 前 5 日已公布過：前一日當沖量要創這段期間新高
            mx = M.dt.shift(2).rolling(5, min_periods=1).max()
            ok &= ~(had13 & (M.dt.shift(1) <= mx))
        return ok
