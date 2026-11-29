# 16. Ganhar na queda: o que 10 anos de dados dizem (laboratório de 29/11/2026)

Código: `advisor/queda.py` · resultado completo: `data/cases/queda-10-anos.json` · roda no GitHub (`queda.yml`).
Dados: 13 ações/ETF da B3 de 28/11/2016 a 27/11/2026, série oficial COTAHIST + ajuste Yahoo, VIX, CDI, e **prêmios reais de opções de PETR4 e BOVA11** (232 vencimentos). O índice ficou abaixo da MM200 em 25% dos dias.
Conta simulada: 2% de risco por operação, posição máx. 25%, até 4 abertas; custos incluídos.

## Por que fizemos (o erro de novembro)
- As compras planejadas eram "comprar na queda" sem evidência: caíram junto com o mercado (contrafactual: −4,4% se executadas).
- O porteiro protegeu (−1,5%), mas ficou de fora da virada (BOVA11 +6,4% na semana de 23/11).

## Resultado

| Família | Estratégia | Veredito | Conta com 2% de risco (10 anos) | Com o índice em baixa |
|---|---|---|---|---|
| Comprar na queda | RSI(2) < 10 (Connors) acima/abaixo da MM200 ou sem filtro | ❌ reprovada | −12% a −22% | perde |
| Comprar na queda | Capitulação (−12% em 20 dias) + estabilização | ❌ reprovada no total | −14% | **+14,5%** (pior queda 15,6%) |
| Comprar na queda | Regra atual do porteiro (3 quedas + fecha acima das 3 máximas) | ⚠️ poucas operações (77) | +6,8% (pior queda 9,4%) | +5,7% (pior queda 5,3%) |
| Virada de regime | **VIX > 30 e volta abaixo de 25 → BOVA11 por 20 pregões** | ✅ aprovada (17 casos) | +2,8% | — |
| Virada de regime | Impulso de +3% no dia com índice em baixa | ❌ reprovada | −1,3% | — |
| Opções (reais) | Trava de BAIXA com puts no modo defensivo | ❌ reprovada (PETR4 e BOVA11) | −11% / −2% | perde |
| Opções (reais) | **Venda mensal de put 5% abaixo (BOVA11)** | ✅ aprovada: 94% de acerto, PF 2,8, 8/10 anos | +39% (25% da conta em garantia) | 30 de 30 ganharam |
| Opções (reais) | Venda mensal de put 5% abaixo (PETR4) | ✅ aprovada: 82% de acerto | +12,6% | 91% de acerto |
| Opções (reais) | **Trava de ALTA com put no modo defensivo (BOVA11)** | ✅ aprovada, mas **precisa de auditoria** (média alta demais) | +16,5% (pior queda 0,5%) | 26 casos, 88% de acerto |
| Opções (reais) | Trava de alta com put (PETR4) no defensivo | ⚠️ fora da amostra fraca | +5,7% | 83% de acerto |
| Opções (estimadas) | Put de proteção só no defensivo | ❌ custa mais do que protege | 6,0% a.a. vs 9,9% comprar e segurar | — |

## O que aprendemos (as cinco lições)
1. **Comprar na queda "porque caiu" não funciona na B3 depois dos custos.** RSI(2), o clássico americano, perde aqui. Só a capitulação com estabilização, e só com o índice em baixa, deu resultado positivo, e pequeno.
2. **Comprar proteção depois que o mercado já caiu é caro.** A trava de baixa com puts perdeu nos 10 anos: quando o medo aparece, a opção já está cara.
3. **Na queda, quem ganha é quem VENDE o medo, com risco limitado.** Vender put (ou trava de alta com put) no modo defensivo ganhou em praticamente todos os meses de baixa: o prêmio é gordo justamente quando o mercado está com medo, e o mercado raramente cai mais 5% em um mês depois de já ter caído.
4. **A virada é um sinal de VIX, não de preço.** "VIX passou de 30 e voltou abaixo de 25" pegou as viradas; "subiu 3% no dia" não.
5. **2% por semana não aparece em nenhuma estratégia testada.** As melhores rendem de 0,04% a 0,07% por semana com risco controlado (de 2% a 4% ao ano acima do CDI). A meta de 2%/semana (≈180% ao ano) exigiria arriscar muito mais por operação: a matemática não fecha com o limite de 2% por operação.

## Limite prático: capital
| Estratégia aprovada | Capital mínimo por 1 lote (100 opções) | Risco máximo de 1 lote |
|---|---|---|
| Venda de put coberta por caixa BOVA11 | ≈ R$ 16.500 de garantia | o ativo cair até zero (na prática, 10-20%) |
| Venda de put coberta por caixa PETR4 | ≈ R$ 4.000 de garantia | idem |
| Trava de alta com put PETR4 (5% e 10% abaixo) | margem ≈ largura x 100 | ≈ R$ 150-200 por lote |
| Trava de alta com put BOVA11 | margem ≈ largura x 100 | ≈ R$ 700-850 por lote |
| Virada do VIX (BOVA11 à vista) | 1 cota ≈ R$ 174 | ≈ R$ 4-6 por cota (stop 2 ATR) |

Com R$ 500 e 2% de risco (R$ 10 por operação), **nenhuma operação de opções cabe**. A primeira que cabe é a trava de alta de PETR4 com ~R$ 7.500-10.000 (2% de risco ≈ R$ 150-200). Com R$ 3.000, só arriscando 5% a 7% por lote, o que o plano proíbe.

## Mudanças no motor
- **Feito no código:** novo sinal no painel (Estratégias 24h), a virada do VIX (`orchestrator.vix_turn_signal`). Disparou em 27/11/2026 (VIX 35,9 em 20/11 → 23,8 em 27/11).
- **Regra de decisão (aplicada por mim nos briefings; código no próximo passo):** o porteiro passa a considerar a família "comprar na queda" como **reprovada**, exceto capitulação + estabilização com o índice em baixa (tamanho reduzido).
- Trava de baixa com put e put de proteção atrasada saem da lista de ferramentas de baixa.
- Venda de put e trava de alta com put no modo defensivo entram como **ferramentas de baixa aprovadas**, liberadas por capital (tabela acima), não por data.

## Próximos testes
- Auditar a trava de alta de BOVA11 (média de 30% por operação é alta: checar liquidez dos anos antigos e preços parados).
- Testar a venda de put em mais ativos líquidos (VALE3, ITUB4, BBAS3) com prêmios reais.
- Combinar a virada do VIX com ações de força relativa (tamanho que cabe na conta).
