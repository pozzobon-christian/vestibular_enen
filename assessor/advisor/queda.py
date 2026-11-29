"""Laboratório "ganhar na queda": comprar na queda, virada de regime e opções.

Responde, com 10 anos de dados, ao erro de nov/2026: o assessor ficou de fora
da virada (BOVA11 +6% na semana) e as compras planejadas caíram junto com o
mercado. Testa três famílias:

1. Comprar na queda (swing de 1 a 10 pregões), entrada na ABERTURA do dia
   seguinte ao sinal, stop/alvo pela máxima/mínima do dia (conservador:
   se tocar os dois, conta stop), custo 0,10% ida e volta:
   - RSI(2) < 10 (Connors & Alvarez, 2009) com e sem filtro de tendência;
   - capitulação: queda de 12%+ em 20 dias e fechamento acima da máxima
     anterior (estabilização);
   - a regra do porteiro: 3 quedas seguidas e fechamento acima das 3 máximas.
2. Virada de regime no índice (BOVA11): VIX volta abaixo de 25 depois de
   passar de 30; impulso de +3% num dia com o índice abaixo da MM200
   (Zweig/"breadth thrust" adaptado).
3. Opções: trava de baixa com put, venda de put depois de queda e put de
   proteção só no modo defensivo. Duas fontes: prêmio ESTIMADO por
   Black-Scholes (vol realizada x 1,15) e prêmio REAL de fechamento da série
   oficial COTAHIST da B3 (PETR4 e BOVA11).

Conta simulada: arrisca 2% por operação (posição máx. 25%), no máximo 4
posições abertas ao mesmo tempo; o resultado vira "% por semana" para
comparar com a meta de 2%/semana. Validação: 2016-2022 descobre, 2023-hoje
confirma.
"""
from __future__ import annotations

import json
import math
from bisect import bisect_left
from dataclasses import dataclass, asdict
from pathlib import Path

from .cases import Bar, load_yahoo_daily, merge_official, SPLIT_YEAR
from .options.pricing import black_scholes

COST_SWING = 0.0010
RISK = 0.02
MAX_POS = 0.25
MAX_OPEN = 4
TICKERS = ["PETR4", "VALE3", "ITUB4", "BBDC4", "BBAS3", "ABEV3", "WEGE3", "PRIO3", "MGLU3", "B3SA3", "SUZB3", "RENT3", "BOVA11"]


@dataclass
class Trade:
    ticker: str; day: str; exit_day: str; ret: float; reason: str; stop_dist: float; bear: bool; kind: str = "acao"


# ----------------------------------------------------------------- indicadores
def adjusted(bars: list[Bar]) -> list[Bar]:
    return [Bar(b.day, b.o * b.adj, b.h * b.adj, b.l * b.adj, b.c * b.adj, 1.0) for b in bars]


def sma(x: list[float], n: int) -> list[float | None]:
    out, s = [], 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def rsi(x: list[float], n: int = 2) -> list[float | None]:
    out: list[float | None] = [None] * len(x)
    if len(x) <= n:
        return out
    g = sum(max(x[i] - x[i - 1], 0) for i in range(1, n + 1)) / n
    l = sum(max(x[i - 1] - x[i], 0) for i in range(1, n + 1)) / n
    out[n] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    for i in range(n + 1, len(x)):
        d = x[i] - x[i - 1]
        g = (g * (n - 1) + max(d, 0)) / n; l = (l * (n - 1) + max(-d, 0)) / n
        out[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    return out


def atr(b: list[Bar], n: int = 14) -> list[float | None]:
    tr = [b[0].h - b[0].l] + [max(b[i].h - b[i].l, abs(b[i].h - b[i - 1].c), abs(b[i].l - b[i - 1].c)) for i in range(1, len(b))]
    return sma(tr, n)


def segments(bars: list[Bar], max_jump: float = 0.35, min_len: int = 260) -> list[list[Bar]]:
    """Corta a série onde há salto diário > 35% (desdobramento mal ajustado entre fontes)."""
    out, cur = [], [bars[0]] if bars else []
    for k in range(1, len(bars)):
        if abs(bars[k].c / bars[k - 1].c - 1) > max_jump or abs(bars[k].o / bars[k - 1].c - 1) > max_jump:
            if len(cur) >= min_len:
                out.append(cur)
            cur = [bars[k]]
        else:
            cur.append(bars[k])
    if len(cur) >= min_len:
        out.append(cur)
    return out


def bear_map(index_bars: list[Bar]) -> dict[str, bool]:
    """Dia -> índice abaixo da MM200 (modo defensivo)."""
    c = [b.c for b in index_bars]; m = sma(c, 200)
    return {b.day: (m[i] is not None and c[i] < m[i]) for i, b in enumerate(index_bars)}


# ------------------------------------------------------------------- simulador
def swing(bars: list[Bar], ticker: str, signal, bear: dict[str, bool], *, stop_atr: float | None, target_atr: float | None,
          max_days: int, exit_rule=None, kind: str = "acao", cost: float = COST_SWING) -> list[Trade]:
    """Sinal no fechamento de i; entra na abertura de i+1; uma operação por vez por ativo."""
    c = [x.c for x in bars]; a = atr(bars); ctx = {"c": c, "s5": sma(c, 5), "s200": sma(c, 200), "rsi2": rsi(c, 2), "atr": a}
    out = []; i = 210
    while i < len(bars) - 2:
        if a[i] and signal(bars, i, ctx):
            e = i + 1; px = bars[e].o
            stop = px - stop_atr * a[i] if stop_atr else px * 0.85
            tgt = px + target_atr * a[i] if target_atr else None
            j = e; reason = "tempo"; xp = bars[min(e + max_days - 1, len(bars) - 1)].c
            while j < len(bars) and j < e + max_days:
                b = bars[j]
                if b.l <= stop:
                    xp = min(b.o, stop) if j > e else stop; reason = "stop"; break
                if tgt and b.h >= tgt:
                    xp = max(b.o, tgt) if j > e else tgt; reason = "alvo"; break
                if exit_rule and exit_rule(bars, j, ctx):
                    xp = b.c; reason = "saida"; break
                xp = b.c; j += 1
            j = min(j, len(bars) - 1)
            out.append(Trade(ticker, bars[e].day, bars[j].day, xp / px - 1 - cost, reason, max((px - stop) / px, 0.01),
                             bear.get(bars[i].day, False), kind))
            i = j + 1
        else:
            i += 1
    return out


def account(trades: list[Trade], risk: float = RISK, max_pos: float = MAX_POS, max_open: int = MAX_OPEN,
            frac_fixed: float | None = None) -> dict:
    """Carteira: 2% de risco por operação, posição máx. 25%, até 4 abertas. Retorna % por semana."""
    if not trades:
        return {"operacoes_na_conta": 0}
    eq = 1.0; peak = 1.0; dd = 0.0; open_exits: list[str] = []; taken = 0
    for t in sorted(trades, key=lambda x: x.day):
        open_exits = [x for x in open_exits if x >= t.day]
        if len(open_exits) >= max_open:
            continue
        f = frac_fixed if frac_fixed is not None else min(risk / t.stop_dist, max_pos)
        eq *= 1 + f * t.ret; taken += 1; open_exits.append(t.exit_day)
        peak = max(peak, eq); dd = max(dd, 1 - eq / peak)
    from datetime import date
    d0 = date.fromisoformat(min(t.day for t in trades)); d1 = date.fromisoformat(max(t.exit_day for t in trades))
    weeks = max((d1 - d0).days / 7, 1)
    wk = eq ** (1 / weeks) - 1
    return {"operacoes_na_conta": taken, "retorno_total_pct": round((eq - 1) * 100, 1),
            "por_semana_pct": round(wk * 100, 3), "por_mes_pct": round(((1 + wk) ** 4.33 - 1) * 100, 2),
            "pior_queda_da_conta_pct": round(dd * 100, 1)}


def stats(trades: list[Trade]) -> dict:
    n = len(trades)
    if not n:
        return {"operacoes": 0}
    r = [t.ret for t in trades]; m = sum(r) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in r) / (n - 1)) if n > 1 else 0
    gw = sum(x for x in r if x > 0); gl = -sum(x for x in r if x <= 0)
    yrs: dict[str, float] = {}
    for t in trades:
        yrs[t.day[:4]] = yrs.get(t.day[:4], 0) + t.ret
    srt = sorted(r); cut = int(n * 0.05)
    trim = srt[cut:n - cut] if n - 2 * cut > 0 else srt
    med = srt[n // 2] if n % 2 else (srt[n // 2 - 1] + srt[n // 2]) / 2
    return {"operacoes": n, "acerto": round(sum(1 for x in r if x > 0) / n, 3), "media_pct": round(m * 100, 3),
            "mediana_pct": round(med * 100, 3), "media_sem_5pct_extremos_pct": round(sum(trim) / len(trim) * 100, 3),
            "profit_factor": round(gw / gl, 2) if gl > 0 else None, "t_stat": round(m / (sd / math.sqrt(n)), 2) if sd > 0 else None,
            "anos_lucrativos": f"{sum(1 for v in yrs.values() if v > 0)}/{len(yrs)}"}


def verdict(trades: list[Trade], min_n: int = 100) -> dict:
    is_ = [t for t in trades if t.day < SPLIT_YEAR]; oos = [t for t in trades if t.day >= SPLIT_YEAR]
    s_all, s_is, s_oos = stats(trades), stats(is_), stats(oos)
    bear = [t for t in trades if t.bear]; s_bear = stats(bear)
    pos, tot = (int(x) for x in s_all.get("anos_lucrativos", "0/1").split("/"))
    crit = {
        f"{min_n}+ operações em 10 anos": s_all.get("operacoes", 0) >= min_n,
        "média > 0 em 2016-2022": (s_is.get("media_pct") or -1) > 0,
        "média > 0 em 2023-hoje (fora da amostra)": (s_oos.get("media_pct") or -1) > 0,
        "profit factor >= 1,2": (s_all.get("profit_factor") or 0) >= 1.2,
        "média sem extremos > 0 (não depende de 1 ou 2 operações)": (s_all.get("media_sem_5pct_extremos_pct") or -1) > 0,
        "conta com 2% de risco termina no lucro": (account(trades).get("retorno_total_pct") or -1) > 0,
        "lucrativa em 6+ de 10 anos": tot > 0 and pos / tot >= 0.6,
        "média > 0 com o índice em baixa": (s_bear.get("media_pct") or -1) > 0,
    }
    return {"10_anos": s_all, "2016_2022": s_is, "2023_hoje": s_oos, "so_com_indice_em_baixa": s_bear,
            "conta_2pct_risco": account(trades), "conta_so_em_baixa": account(bear),
            "maiores_ganhos": [{"ativo": t.ticker, "dia": t.day, "pct": round(t.ret * 100, 2)} for t in sorted(trades, key=lambda t: -t.ret)[:5]],
            "maiores_perdas": [{"ativo": t.ticker, "dia": t.day, "pct": round(t.ret * 100, 2)} for t in sorted(trades, key=lambda t: t.ret)[:5]],
            "aprovado": all(crit.values()), "criterios": crit}


# -------------------------------------------------------- 1) comprar na queda
def _rsi_low(lim=10):
    return lambda b, i, x: x["rsi2"][i] is not None and x["rsi2"][i] < lim

DIP = {
    "rsi2_acima_mm200": ("RSI(2)<10 com a ação acima da MM200; sai quando fecha acima da MM5 (até 10 pregões), stop 3 ATR",
                         lambda b, i, x: _rsi_low()(b, i, x) and x["s200"][i] and x["c"][i] > x["s200"][i],
                         dict(stop_atr=3, target_atr=None, max_days=10, exit_rule=lambda b, j, x: x["s5"][j] and x["c"][j] > x["s5"][j])),
    "rsi2_qualquer_regime": ("RSI(2)<10 sem filtro; mesma saída", _rsi_low(),
                             dict(stop_atr=3, target_atr=None, max_days=10, exit_rule=lambda b, j, x: x["s5"][j] and x["c"][j] > x["s5"][j])),
    "rsi2_abaixo_mm200": ("RSI(2)<5 com a ação ABAIXO da MM200 (comprar na queda num mercado ruim); saída rápida: MM5 ou 5 pregões",
                          lambda b, i, x: _rsi_low(5)(b, i, x) and x["s200"][i] and x["c"][i] < x["s200"][i],
                          dict(stop_atr=2, target_atr=None, max_days=5, exit_rule=lambda b, j, x: x["s5"][j] and x["c"][j] > x["s5"][j])),
    "capitulacao_estabilizacao": ("queda de 12%+ desde a máxima de 20 dias e fechamento acima da máxima de ontem; alvo 2 ATR, stop 1,5 ATR, até 10 pregões",
                                  lambda b, i, x: max(y.h for y in b[i - 20:i]) > 0 and b[i].c / max(y.h for y in b[i - 20:i]) - 1 <= -0.12 and b[i].c > b[i - 1].h,
                                  dict(stop_atr=1.5, target_atr=2, max_days=10)),
    "regra_do_porteiro": ("3 fechamentos em queda e depois fechamento acima das 3 máximas anteriores e da MM5; alvo 2 ATR, stop 1 ATR",
                          lambda b, i, x: i > 5 and all(b[k].c < b[k - 1].c for k in (i - 3, i - 2, i - 1)) and b[i].c > max(y.h for y in b[i - 3:i]) and x["s5"][i] and b[i].c > x["s5"][i],
                          dict(stop_atr=1, target_atr=2, max_days=10)),
}


# --------------------------------------------------------- 2) virada de regime
def regime_turn(idx: list[Bar], vix: dict[str, float], bear: dict[str, bool]) -> dict:
    days = [b.day for b in idx]
    vx = [vix.get(d) for d in days]
    def vix_back(b, i, x):
        if vx[i] is None or vx[i - 1] is None:
            return False
        win = [v for v in vx[max(0, i - 20):i] if v is not None]
        return bool(win) and max(win) >= 30 and vx[i] < 25 <= vx[i - 1]
    def thrust(b, i, x):
        return bear.get(b[i].day, False) and b[i].c / b[i - 1].c - 1 >= 0.03
    def thrust_vix(b, i, x):
        return thrust(b, i, x) and vx[i] is not None and vx[i - 1] is not None and vx[i] < vx[i - 1]
    out = {}
    for name, desc, sig, kw in [
        ("vix_volta_abaixo_de_25", "VIX passou de 30 nos últimos 20 dias e fecha abaixo de 25: compra BOVA11, segura 20 pregões, stop 2 ATR", vix_back, dict(stop_atr=2, target_atr=None, max_days=20)),
        ("impulso_de_3pct_na_baixa", "BOVA11 sobe 3%+ num dia com o índice abaixo da MM200: segura 10 pregões, stop 1,5 ATR", thrust, dict(stop_atr=1.5, target_atr=None, max_days=10)),
        ("impulso_na_baixa_com_vix_caindo", "o mesmo impulso, só com VIX caindo no dia", thrust_vix, dict(stop_atr=1.5, target_atr=None, max_days=10)),
    ]:
        tr = swing(idx, "BOVA11", sig, bear, **kw)
        v = verdict(tr, min_n=8)
        v["descricao"] = desc
        v["casos"] = [{"dia": t.day, "resultado_pct": round(t.ret * 100, 2), "saida": t.reason} for t in tr][-15:]
        out[name] = v
    return out


# ---------------------------------------------------- 3) opções (estimadas)
def _rv(c: list[float], i: int, n: int = 21) -> float:
    r = [math.log(c[k] / c[k - 1]) for k in range(i - n + 1, i + 1)]
    m = sum(r) / n
    return math.sqrt(sum((x - m) ** 2 for x in r) / (n - 1)) * math.sqrt(252)


def options_estimated(idx: list[Bar], bear: dict[str, bool], cdi: dict[str, float], ticker: str = "BOVA11",
                      vrp: float = 1.15, skew: float = 0.03, cost_frac: float = 0.05) -> dict:
    """Prêmios por Black-Scholes. skew: +3 pontos de vol nas puts fora do dinheiro."""
    c = [b.c for b in idx]; days = [b.day for b in idx]
    def rf(i):
        return sum(cdi.get(days[j], 0.0004) for j in range(i - 20, i + 1)) / 21 * 252
    spread, sellput, prot_curve, bh_curve = [], [], [1.0], [1.0]
    i = 210
    while i + 21 < len(idx):
        s0 = c[i]; s1 = c[i + 21]; t = 21 / 252; vol = max(_rv(c, i) * vrp, 0.08); r = rf(i)
        dfn = bear.get(days[i], False)
        # (a) trava de baixa: compra put ATM, vende put 95%
        if dfn:
            debit = black_scholes(s0, s0, t, r, vol, "put") - black_scholes(s0, 0.95 * s0, t, r, vol + skew, "put")
            pay = max(s0 - s1, 0) - max(0.95 * s0 - s1, 0)
            if debit > 0:
                spread.append(Trade(ticker, days[i], days[i + 21], pay / debit - 1 - cost_frac, "vencimento", 1.0, True, "trava_baixa"))
        # (b) venda de put 5% fora após queda de 5% em 5 dias (caixa como garantia rende CDI)
        if c[i] / c[i - 5] - 1 <= -0.05:
            k = 0.95 * s0; prem = black_scholes(s0, k, t, r, vol + skew, "put") * (1 - cost_frac)
            ret = (prem - max(k - s1, 0)) / k + r * t
            sellput.append(Trade(ticker, days[i], days[i + 21], ret, "vencimento", 1.0, dfn, "venda_put"))
        # (c) put de proteção 5% fora só no modo defensivo, sobre BOVA11 comprado
        hedge = 0.0; payoff = 0.0
        if dfn:
            hedge = black_scholes(s0, 0.95 * s0, t, r, vol + skew, "put") * (1 + cost_frac); payoff = max(0.95 * s0 - s1, 0)
        prot_curve.append(prot_curve[-1] * (s1 + payoff - hedge) / s0)
        bh_curve.append(bh_curve[-1] * s1 / s0)
        i += 21
    def cagr(curve):
        yrs = len(curve) / 12
        return round((curve[-1] ** (1 / yrs) - 1) * 100, 2) if yrs > 0 and curve[-1] > 0 else None
    def mdd(curve):
        p, d = curve[0], 0
        for v in curve:
            p = max(p, v); d = max(d, 1 - v / p)
        return round(d * 100, 1)
    vs = verdict(spread, min_n=30); vs["conta_2pct_risco"] = account(spread, frac_fixed=RISK)
    vp = verdict(sellput, min_n=30); vp["conta_2pct_risco"] = account(sellput, frac_fixed=MAX_POS)
    return {
        "fonte": "ESTIMADO (Black-Scholes, vol implícita = vol realizada 21d x 1,15; puts fora do dinheiro +3 pontos; custo 5% do prêmio)",
        "trava_de_baixa_no_modo_defensivo": {"descricao": "índice abaixo da MM200: compra put no dinheiro e vende put 5% abaixo, 21 pregões; arrisca 2% da conta (o débito)", **vs},
        "venda_de_put_apos_queda": {"descricao": "ação caiu 5%+ em 5 pregões: vende put 5% abaixo, 21 pregões, garantia em caixa rendendo CDI; 25% da conta como garantia", **vp},
        "put_de_protecao_so_no_defensivo": {"descricao": "BOVA11 comprado; compra put 5% abaixo só quando o índice está abaixo da MM200",
                                            "cagr_pct": cagr(prot_curve), "pior_queda_pct": mdd(prot_curve),
                                            "comprar_e_segurar_cagr_pct": cagr(bh_curve), "comprar_e_segurar_pior_queda_pct": mdd(bh_curve)},
    }


# ------------------------------------------------------ 3b) opções (reais B3)
def options_real(spot: list, opts: list, bear: dict[str, bool], cdi: dict[str, float], ticker: str, cost_frac: float = 0.05) -> dict:
    """Prêmios REAIS (último negócio do dia) da série COTAHIST. Para cada vencimento,
    entra ~21 pregões antes, no fechamento; liquida pelo valor intrínseco no fechamento
    do dia do vencimento. Só usa séries com negócio no dia de entrada."""
    if not spot or not opts:
        return {"erro": "sem dados COTAHIST"}
    sp = {b.day: b.close for b in spot}; days = sorted(sp)
    by_day: dict[str, list] = {}
    for o in opts:
        if o.kind == "put":
            by_day.setdefault(o.day, []).append(o)
    expiries = sorted({o.expiry for o in opts if o.kind == "put" and o.expiry in sp})
    spread, sellput = [], []
    for ex in expiries:
        k = bisect_left(days, ex)
        if k < 22:
            continue
        d0 = days[k - 21]; s0 = sp[d0]; s1 = sp[ex]
        chain = [o for o in by_day.get(d0, []) if o.expiry == ex and o.trades >= 3 and o.close > 0.01]
        if len(chain) < 2:
            continue
        atm = min(chain, key=lambda o: abs(o.strike - s0))
        otm = min(chain, key=lambda o: abs(o.strike - 0.95 * s0))
        dfn = bear.get(d0, False)
        if dfn and otm.strike < atm.strike and abs(atm.strike / s0 - 1) < 0.03 and abs(otm.strike / s0 - 0.95) < 0.03:
            debit = atm.close - otm.close
            if debit > 0.01:
                pay = max(atm.strike - s1, 0) - max(otm.strike - s1, 0)
                spread.append(Trade(ticker, d0, ex, pay / (debit * (1 + cost_frac)) - 1, "vencimento", 1.0, True, "trava_baixa_real"))
        i0 = days.index(d0)
        if i0 >= 5 and s0 / sp[days[i0 - 5]] - 1 <= -0.05 and abs(otm.strike / s0 - 0.95) < 0.03:
            r_cdi = sum(cdi.get(days[j], 0.0004) for j in range(i0, k))
            ret = (otm.close * (1 - cost_frac) - max(otm.strike - s1, 0)) / otm.strike + r_cdi
            sellput.append(Trade(ticker, d0, ex, ret, "vencimento", 1.0, dfn, "venda_put_real"))
    vs = verdict(spread, min_n=20); vs["conta_2pct_risco"] = account(spread, frac_fixed=RISK)
    vp = verdict(sellput, min_n=20); vp["conta_2pct_risco"] = account(sellput, frac_fixed=MAX_POS)
    extra = _real_put_credit(sp, days, by_day, expiries, bear, cdi, ticker, cost_frac)
    return {**extra, "fonte": f"REAL: prêmios de fechamento COTAHIST/B3 ({ticker}), {len(expiries)} vencimentos; custo 5% do prêmio",
            "trava_de_baixa_no_modo_defensivo": vs, "venda_de_put_apos_queda": vp}


def _real_put_credit(sp, days, by_day, expiries, bear, cdi, ticker, cost_frac) -> dict:
    """Estratégias de crédito com puts (prêmios reais):
    - venda mensal de put 5% abaixo, todo mês (prêmio de risco de volatilidade), garantia em caixa + CDI;
    - trava de alta com put: vende put 5% abaixo e compra put 10% abaixo (risco limitado = largura - crédito),
      todo mês e só depois de queda de 5% em 5 pregões."""
    monthly, bps_all, bps_drop, bps_bear = [], [], [], []
    for ex in expiries:
        k = bisect_left(days, ex)
        if k < 22:
            continue
        d0 = days[k - 21]; s0 = sp[d0]; s1 = sp[ex]; i0 = k - 21
        chain = [o for o in by_day.get(d0, []) if o.expiry == ex and o.trades >= 3 and o.close > 0.01]
        if len(chain) < 2:
            continue
        p95 = min(chain, key=lambda o: abs(o.strike - 0.95 * s0)); p90 = min(chain, key=lambda o: abs(o.strike - 0.90 * s0))
        r_cdi = sum(cdi.get(days[j], 0.0004) for j in range(i0, k))
        dfn = bear.get(d0, False)
        if abs(p95.strike / s0 - 0.95) < 0.03:
            monthly.append(Trade(ticker, d0, ex, (p95.close * (1 - cost_frac) - max(p95.strike - s1, 0)) / p95.strike + r_cdi,
                                 "vencimento", 1.0, dfn, "venda_put_mensal"))
        if abs(p95.strike / s0 - 0.95) < 0.03 and abs(p90.strike / s0 - 0.90) < 0.03 and p90.strike < p95.strike:
            credit = (p95.close - p90.close) * (1 - cost_frac); width = p95.strike - p90.strike; risk = width - credit
            if credit > 0 and risk > 0:
                loss = max(p95.strike - s1, 0) - max(p90.strike - s1, 0)
                t = Trade(ticker, d0, ex, (credit - loss) / risk, "vencimento", 1.0, dfn, "trava_alta_put")
                bps_all.append(t)
                if i0 >= 5 and s0 / sp[days[i0 - 5]] - 1 <= -0.05:
                    bps_drop.append(t)
                if dfn:
                    bps_bear.append(t)
    def pack(tr, frac, desc, n=20):
        v = verdict(tr, min_n=n); v["conta"] = account(tr, frac_fixed=frac); v["descricao"] = desc; return v
    return {"venda_de_put_mensal": pack(monthly, MAX_POS, "todo mês vende put 5% abaixo; 25% da conta como garantia em caixa (rende CDI)"),
            "trava_de_alta_com_put_todo_mes": pack(bps_all, RISK, "todo mês: vende put 5% abaixo e compra put 10% abaixo; arrisca 2% da conta"),
            "trava_de_alta_com_put_apos_queda": pack(bps_drop, RISK, "só depois de queda de 5%+ em 5 pregões; arrisca 2% da conta", n=10),
            "trava_de_alta_com_put_no_modo_defensivo": pack(bps_bear, RISK, "só com o índice abaixo da MM200; arrisca 2% da conta", n=10)}


# --------------------------------------------------------------------- runner
def run(out: Path = Path("data/cases/queda-10-anos.json"), use_official: bool = True) -> dict:
    from datetime import date
    errors: list[str] = []; data: dict[str, list[Bar]] = {}
    official: dict[str, list] = {}; opts: dict[str, list] = {"PETR": [], "BOVA": []}
    if use_official:
        from .b3.cotahist import fetch_year_full
        for y in range(date.today().year - 9, date.today().year + 1):
            try:
                bs, os_ = fetch_year_full(y, set(TICKERS), ("PETR", "BOVA"))
                for b in bs:
                    official.setdefault(b.ticker, []).append(b)
                for o in os_:
                    opts[o.code[:4]].append(o)
            except Exception as e:  # noqa: BLE001
                errors.append(f"COTAHIST {y}: {type(e).__name__}: {str(e)[:80]}")
    for t in TICKERS:
        try:
            yb = load_yahoo_daily(t)
            data[t] = adjusted(merge_official(yb, official.get(t, [])) if official.get(t) else yb)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t}: {type(e).__name__}: {str(e)[:80]}")
    vix: dict[str, float] = {}
    try:
        vix = {b.day: b.c for b in load_yahoo_daily("^VIX", "US")}
    except Exception as e:  # noqa: BLE001
        errors.append(f"VIX: {e}")
    cdi = {}
    p = Path("data/cases/cdi.json")
    if p.exists():
        cdi = json.loads(p.read_text(encoding="utf-8"))
    idx = data.get("BOVA11", [])
    bear = bear_map(idx) if idx else {}
    rep: dict = {"metodo": __doc__.strip(), "erros": errors,
                 "periodo": f"{idx[0].day} a {idx[-1].day}" if idx else None,
                 "dias_com_indice_em_baixa_pct": round(100 * sum(bear.values()) / max(len(bear), 1), 1),
                 "comprar_na_queda": {}, "virada_de_regime": {}, "opcoes_estimadas": {}, "opcoes_reais": {}}
    for name, (desc, sig, kw) in DIP.items():
        tr = [t for tk, bars in data.items() for seg in segments(bars) for t in swing(seg, tk, sig, bear, **kw)]
        rep["comprar_na_queda"][name] = {"descricao": desc, **verdict(tr)}
    if idx:
        rep["virada_de_regime"] = regime_turn(idx, vix, bear)
        rep["opcoes_estimadas"] = options_estimated(idx, bear, cdi)
    for pref, tk in (("PETR", "PETR4"), ("BOVA", "BOVA11")):
        try:
            rep["opcoes_reais"][tk] = options_real(official.get(tk, []), opts[pref], bear, cdi, tk)
        except Exception as e:  # noqa: BLE001
            rep["opcoes_reais"][tk] = {"erro": f"{type(e).__name__}: {str(e)[:100]}"}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=lambda o: asdict(o) if hasattr(o, "__dataclass_fields__") else str(o)), encoding="utf-8")
    return rep


if __name__ == "__main__":
    r = run()
    print(json.dumps({k: (v if k in ("erros", "periodo") else "ok") for k, v in r.items()}, ensure_ascii=False))
