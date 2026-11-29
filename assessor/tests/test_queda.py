import math
from advisor.cases import Bar
from advisor import queda
from advisor.b3.cotahist import parse_option_line


def _bars(n=400, seed=1):
    import random
    random.seed(seed); p = 100.0; out = []
    for i in range(n):
        r = random.gauss(0, 0.02); o = p; c = p * (1 + r)
        out.append(Bar(f"20{16 + i // 250:02d}-{1 + (i // 21) % 12:02d}-{1 + i % 21:02d}", o, max(o, c) * 1.005, min(o, c) * 0.995, c, 1.0)); p = c
    return out


def test_rsi_bounds_and_direction():
    up = [float(i) for i in range(1, 30)]
    assert queda.rsi(up, 2)[-1] == 100.0
    down = [float(30 - i) for i in range(29)]
    assert queda.rsi(down, 2)[-1] < 1


def test_swing_and_account_run():
    bars = _bars(); bear = {b.day: True for b in bars}
    desc, sig, kw = queda.DIP["rsi2_qualquer_regime"]
    tr = queda.swing(bars, "X", sig, bear, **kw)
    assert tr and all(t.exit_day >= t.day for t in tr)
    acc = queda.account(tr)
    assert acc["operacoes_na_conta"] <= len(tr) and "por_semana_pct" in acc
    v = queda.verdict(tr, min_n=1)
    assert set(v) >= {"10_anos", "2016_2022", "2023_hoje", "aprovado"}


def test_stop_counted_before_target_same_day():
    bars = [Bar(f"2020-01-{i:02d}", 100, 100.5, 99.5, 100, 1.0) for i in range(1, 30)] * 9
    bars = [Bar(f"d{i:04d}", b.o, b.h, b.l, b.c, 1.0) for i, b in enumerate(bars)]
    bars[220] = Bar(bars[220].day, 100, 130, 70, 100, 1.0)   # toca stop e alvo no mesmo dia
    sig = lambda b, i, x: i == 218
    tr = queda.swing(bars, "X", sig, {}, stop_atr=1, target_atr=1, max_days=5)
    assert tr[0].reason == "stop" and tr[0].ret < 0


def test_parse_option_line_put():
    line = [" "] * 245
    def put(a, b, s): line[a:b] = list(s.rjust(b - a, "0") if s.isdigit() else s.ljust(b - a))
    put(0, 2, "01"); put(2, 10, "20240105"); put(12, 24, "PETRM350"); put(24, 27, "080")
    put(108, 121, "123"); put(147, 152, "17"); put(188, 201, "3500"); put(202, 210, "20240119"); put(210, 217, "1")
    o = parse_option_line("".join(line), ("PETR",))
    assert o and o.kind == "put" and o.strike == 35.0 and o.close == 1.23 and o.expiry == "2024-01-19" and o.trades == 17
    assert parse_option_line("".join(line), ("VALE",)) is None


def test_segments_cut_on_split_jump():
    bars = [Bar(f"d{i:04d}", 100, 101, 99, 100, 1.0) for i in range(300)] + [Bar(f"e{i:04d}", 50, 51, 49, 50, 1.0) for i in range(300)]
    segs = queda.segments(bars)
    assert len(segs) == 2 and len(segs[0]) == 300 and len(segs[1]) == 300


def test_vix_turn_signal_fires_and_not():
    from advisor.orchestrator import vix_turn_signal
    days = [f"d{i:02d}" for i in range(30)]
    bova = [(d, 0, 100 + i * 0.1) for i, d in enumerate(days)]
    vix = [20.0] * 22 + [32, 30, 28, 27, 26, 26, 25.5, 24]
    s = vix_turn_signal(vix, days, bova)
    assert s["posicao"] == "SINAL DE COMPRA" and s["disparou_em"] == "d29" and s["stop"] < s["preco_ref"]
    calm = [18.0] * 30
    assert vix_turn_signal(calm, days, bova)["posicao"] == "sem sinal"
