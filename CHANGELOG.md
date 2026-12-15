# Changelog

All notable changes to this project are documented here. Format loosely follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); this file starts tracking from the cleanup below rather than reconstructing prior history from commits.

## [Unreleased] — features espectrais (Fourier) testadas e descartadas (negativo, sem ship)

### Measured
- Experimento pré-registrado (2026-12-15): bloco espectral causal (janela trailing 128, Hann + rFFT, 6 features) nos 4 braços A baseline / B +espectral / C só espectral / D placebo, no purged walk-forward do tree-study (ridge/unconstrained, 10 nomes B3, 15 folds, custos 5+5+2 bps, DSR com N=15). B: Sharpe líq. OOS 0,933 vs A 0,903 (ganho < 0,15), DSR 0,507, venceu 5/15 folds, e o placebo D (1,064) venceu os dois — critério de adoção falhou em 3 de 5 condições. Bloco descartado, sem repescagem de janela. Relatório em `docs/reports/spectral-features-20261215.md`, reprodução em `python -m app.harness.spectral_study` (só fixtures, determinístico); módulo puro `spectral_features` em `app/models/spectral.py` com teste de causalidade por truncamento. Paper only.

## [Unreleased] — experiência do cliente: alertas ativos dos monitores e guia inicial

### Added
- Alertas ativos de mudança de estado nos monitores (`d4e8b2c1a901_monitor_notifications.py`, `app/services/monitor_alerts.py`, `app/services/monitor_job.py`): transições gravam notificação in-app (`GET /api/client/monitors/notifications`, marcar lida / todas lidas) e disparam opcionalmente e-mail SMTP (`ATOM_SMTP_*`) ou webhook HTTPS validado (`GET/PUT /api/client/monitors/alert-prefs`). Loop periódico em background opt-in via `ATOM_MONITOR_JOB=1` ou `ATOM_WORKER_MONITOR=1`.
- Sino de alertas não lidos no topo do app, painel de alertas recentes e preferências em `/cliente/monitores`.
- Guia inicial não-bloqueante de 3 passos no primeiro acesso em `/cliente` (`src/components/ClientOnboarding.tsx`), persistido em `localStorage` e reabrível pelo botão "Guia inicial (3 passos)".
- Carteira mista em `/cliente`: botões por perna (`Acompanhar <TICKER>`) e declaração em lote (`Declarar monitores da carteira (N)`) apenas para pernas dimensionadas; links de `/cliente/jornada` e dos alertas abrem diretamente o monitor selecionado via `?id=`.

### Fixed
- `/cliente/jornada`: lê o diário paper via `GET /api/client/paper-operations` (escopado por `owner`), evitando 403 quando `ATOM_CLIENT_MODE=true`.
- Badge de alertas no `AppBar` sincroniza após leitura/check na mesma página e remoção de monitor limpa `?id=` da URL.
- Hyperliquid (`/api/broker/hyperliquid/*`): exige papel de operador mesmo com `ATOM_CLIENT_MODE=false`, valida trava de mainnet antes de instanciar `Exchange` no `/cancel` e executa chamadas síncronas do SDK via `asyncio.to_thread`.

## [Unreleased] — experiência do cliente: Minha jornada

### Added
- `/cliente/jornada`: linha do tempo única do cliente, juntando o diário paper (`/paper-trades/operations`) e os monitores. Resumo (aguardando / em andamento / risco reservado), estado e alertas por item; se uma das fontes falha a outra continua visível, com aviso. Links a partir da operação pronta e dos monitores e item no menu.

## [Unreleased] — experiência do cliente: operação pronta → monitor

### Added
- Botão "Acompanhar com monitor" na operação pronta (ativo único): abre `/cliente/monitores` com ticker, direção, entrada, stop, alvo, horizonte, vol medida e tamanho já preenchidos, sem redigitar. A declaração continua explícita (o cliente confirma).

## [Unreleased] — gate de prontidão do piloto

### Added
- `scripts/preflight-pilot.py`: valida o `.env.prod` antes da ativação (permissões, segredo, Postgres, HTTPS, registro fechado, trading real desligado, bind em loopback). Testes em `backend/tests/test_operations.py`; uso em `docs/PILOT-DEPLOYMENT.md`.

### Tests
- Hyperliquid: caminhos de bloqueio em mainnet, ordem limite, conta e falhas do SDK (cobertura da API 73% → 93%).

## [Unreleased] — round 41: empírico com janela móvel testado e morto (negativo, sem ship)

### Measured
- Bandas empíricas com janela móvel (últimos 20 / 40 blocos-h, pré-registradas, N=2): cobertura PIOR que a empírica de histórico cheio nas quatro células (75,7–85,4% contra 87,5–93,1%); janela curta estreita as bandas mais rápido do que se adapta. Nada shipado.
- Nota em `docs/reports/rolling-empirical-20261201.md`, reprodução em `backend/research_rolling_empirical.py` (só fixtures). Empírico de histórico cheio segue como melhor candidato.

## [Unreleased] — deploy pula em vez de falhar sem droplet

### Fixed
- `ATOM Deploy` falhava em todo push (`missing server host`: secrets `DO_*` nunca configurados). O job agora é pulado enquanto `DO_HOST` estiver vazio; config parcial (host sem chave/usuário) continua falhando alto no passo ssh. Segredos documentados em `docs/PRODUCTION.md:59`.

## [Unreleased] — round 40: empírico condicional a regime testado e morto (negativo, sem ship)

### Measured
- Bandas empíricas condicionadas ao estado de vol (proxy realized-vol 60d vs mediana expanding, split a priori, N=1): PIORAM ou empatam nas quatro células — ETH h21 colapsa a 77,6% contra 91,9% da empírica cheia. Split raso + estados ruidosos: o ruído de estimação come o ganho. Nada shipado.
- Nota em `docs/reports/regime-conditional-empirical-20261122.md`, reprodução em `backend/research_regime_empirical.py` (só fixtures, determinístico). Candidato restante: janelas móveis (w252 ingênuo já falhou em sondagem).

## [Unreleased] — round 39: bandas empíricas restauram a cobertura a 90%

### Added
- `dist="empirical"` em `interval_coverage` (`POST /api/desk/calibration/coverage`, com `min_blocks`): bandas por quantis dos blocos-h passados não sobrepostos (causal, sem modelo de vol); blocos iniciais pulados até `min_blocks` blocos existirem (`blocks_skipped_warmup` ecoado). Só existe na calibração — `/simulate` recebe um dial de vol, não um histórico.
- Grade estendida com `lam90` (EWMA λ=0,90, nível 90% só) e empírico nos dois níveis. Relatório em `docs/reports/calibration-emp-20261122.md`, com teste de reprodução e trava de que as células normal/t repetem o relatório congelado de round 38.

### Measured
- Empírico a 90%: 87,5–93,1% nas quatro células (PETR4/ETH × 5/21d) — cobertura restaurada ao custo de bandas 13–23% mais largas e dos primeiros blocos de h=21 pulados. A 98%, empata ou supera o t4 nas quatro células.
- EWMA mais rápido (λ=0,90) PIOROU a cobertura nas quatro células: o shortfall não é lentidão de escala. Restam como trabalho futuro: vol por regime e janelas móveis para o empírico.

## [Unreleased] — round 38: motor t-Student no simulador + recalibração (achado negativo a 90%)

### Added
- `dist="student_t"` com `df` declarado em `simulate_levels` (`POST /api/client/simulate`): choques diários t em variância unitária, de modo que `vol_annual` mantém o sentido; `model: student_t_constant_vol`, correção de drift gaussiana divulgada no `what_broke`. Default segue `normal`.
- Mesmo motor em `interval_coverage` (`POST /api/desk/calibration/coverage`): bandas t por quantil Monte Carlo semeado das somas de h dias (mesmo modelo diário do simulador, sem atalho fechado para a convolução), com `n_sims`/`mc_seed` ecoados.
- Seletor de choques (Normal / t-Student df 5) no `SimulationCard`, com rótulo do motor vindo da resposta.
- `python -m app.models.calibration --from-fixtures`: grade normal vs t(4,5,6,8) sobre o snapshot versionado (PETR4 + ETHUSDT), com teste de reprodução do JSON. Relatório em `docs/reports/calibration-t-20261118.md`.

### Measured
- A 90% nominais, os motores t empatam com o gaussiano (±1,2pp nas quatro células; bandas t4 até 4% mais estreitas): caudas diárias mais pesadas NÃO restauram a cobertura central. A 98%, t4 ganha 0–2 blocos por célula e nunca perde.
- O motor t fica pelo que faz: ES 95 maior no simulador (8/8 seeds no plano ilustrativo). O shortfall de cobertura segue em aberto (escala/regime/quantil empírico são trabalho futuro).

## [Unreleased] — Deribit keyless options feed

### Added
- `app/services/deribit_feed.py`: public chain snapshots, index price and IV surface builder (no key). B3 options verified unavailable keyless (yahoo: none) — blocked on vendor.

## [Unreleased] — Hyperliquid broker link (testnet-first)

### Added
- Conector de corretagem Hyperliquid (`/api/broker/hyperliquid`): status, mercados, conta, ordem e cancelamento via SDK oficial. Testnet por padrão; mainnet exige `HYPERLIQUID_LIVE_TRADING=true` + `live=true` por ordem + teto de nocional (padrão $100). Chave de API wallet (sem poder de saque), nunca a master. Doc em `docs/HYPERLIQUID-TRADING.md`.

## [Unreleased] — net-net B3 descartado (registro negativo)

### Added
- As 32 variações do net-net de Graham na B3 entram no `TrialRegistry` (família `b3_graham_net_net`, status `rejected`) com Sharpe, PSR, DSR, MinTRL, CAGR bruto/líquido e datas da amostra. Evidência em `docs/NET-NET-B3.md` e `docs/reports/net-net-b3.json`. O `gate_trial` de outra família soma essas 32 ao N quando o DSR usa a contagem bruta. `eligible_for_live_trading` permanece false. O código do backtest fica no branch `cursor/b3-net-net-graham-a7b2`.

## [Unreleased] — round 37: staleness por modo (fresco vs atrasado)

### Fixed
- Oráculo: limiar de velhice agora depende de (classe, modo) — feeds atrasados ganham 25min em ações (atraso esperado ~15min + margem) em vez de cair na régua de 5min; modos desconhecidos com timestamp seguem na régua estrita. Resposta inclui `stale_after_s` por fonte.

## [Unreleased] — pairs backtest PnL on gross notional (paper)

## [Unreleased] — round 36: vol medida, custos e calibração publicada

### Fixed
- Simulação parte da vol anual medida no histórico (`volatility.used`) em vez de 30% fixos; sem medida, declara o fallback.
- `cost_estimate` no payload (hipótese documentada 10bps/lado sobre o nocional) pré-preenche o campo de custos; sem nocional, sem estimativa.
- CI: gate npm passa a auditar produção (`--omit=dev`); picomatch ReDoS sem patch (só devDeps) vira informativo + aceite documentado.

### Added
- Primeira medição de cobertura dos intervalos GBM (PETR4/BTC, 5/21d): 83,9–87,9% contra 90% nominais. Relatório em `docs/reports/calibration-gbm-20261117.md`.

## [Unreleased] — pairs backtest PnL on gross notional (paper)

### Fixed
- `cointegration.pairs_backtest` (desk `POST /api/desk/pairs/backtest`) applied OLS share-count β to percent returns (`r_y − β r_x`) and rehedged every bar. ETH/SOL wiped the simulated book (−100%, vol ~618%). PnL is now `(Δy − β0 Δx) / (|y|+|β0||x|)`, β frozen at entry, fill t+1, one-way cost (c+s) of gross two-leg notional. `eligible_for_live_trading` permanece false.
- ETH/SOL paper pipeline (`stat_arb_paper.PaperBook.mark`) already marked cash + qty×mid with `entry_beta` frozen; regression test locks that it is not `r_y − β r_x`.

## [Unreleased] — round 36: barreiras triplas, meta-rótulo e portão DSR (paper)

### Added
- Registro append-only de toda variante testada (`app.models.afml.trials.TrialRegistry`) e portão de promoção a paper: DSR de Bailey & López de Prado ≥ 0,95, retornos líquidos de taxa/spread, assimetria, curtose e MinTRL. PSR/DSR continuam em `winners_curse` — o gate não duplica a fórmula.
- Rótulos de três barreiras (alvo, stop, prazo) líquidos de custo, no lugar de «subiu ou desceu», e meta-rótulo com PurgedKFold + embargo: o primário dá a direção; o segundo modelo estima P(a operação dar certo). Abaixo do limiar não entra; acima, define o tamanho.
- Primeiro teste no sinal de pares já existente (Gatev / Avellaneda–Lee, cointegração expanding). Relatório reproduzível em `docs/reports/pairs-meta-label-oos.md`. `POST /api/desk/pairs/meta-label`. `eligible_for_live_trading` permanece false.
- Mesma receita em dados reais (B3 diário + ETH/SOL à vista), pares escolhidos por tese econômica a priori, N = todo par × primário e meta. Snapshot versionado em `backend/tests/fixtures/pairs_real/`. Relatório `docs/reports/pairs-meta-label-oos-real.md`. Paper only.
- Auditoria ETH/SOL + features informativas (taker Binance.US, funding OKX+Hyperliquid, OI OKX, BTC lead) e veto de regime escolhido só no fold de treino. Família `pairs_eth_sol_audit`, N=4. Relatório `docs/reports/pairs-eth-sol-audit-oos.md`. Nenhuma variante passou no DSR. `eligible_for_live_trading` permanece false.

### Fixed
- PnL de pares era `r_y − β_shares · r_x` (β OLS em nível). Passa a ser retorno sobre o nocional bruto das duas pernas, hedge congelado na entrada, custo 2×(taxa+spread) do bruto. O +7,2% líquido/trade do ETH/SOL era o bug de unidade; o número auditado é −1,366%.

## [Unreleased] — round 35: Hyperliquid no oráculo (spot, book, mark/funding/OI)

### Added
- `fetch_hyperliquid_book` (top-of-book `l2Book` com timestamp da exchange) e `fetch_hyperliquid_asset_ctx` (`markPx`, `funding`, `openInterest` via `metaAndAssetCtxs`), keyless, com fixtures reais gravadas.
- Oráculo cripto agora arbitra Binance + Hyperliquid + yfinance; HL entra com `data_mode: realtime` (snapshot de livro com horário da exchange).
- 7 testes novos (parsers, fetches com client mockado, arbitragem de 3 fontes).

## [Unreleased] — round 34: guarda de tamanho não dimensionado

### Fixed
- `/cliente` não inventa mais tamanho: quantidade zero (ex.: sem câmbio USD/BRL) mostra "não dimensionado" com o motivo, esconde o nocional zerado e desativa a simulação em vez de simular 1 unidade silenciosamente.

## [Unreleased] — round 33: lab de vetorização (loops em série de preço)

`for i in range(len(df))` com `.iloc[i]` encerra a avaliação numa mesa. Não é estilo: é 50–100× mais lento, look-ahead i vs i-1, e 10 vs 10.000 hipóteses por dia.

### Added
- `POST /api/desk/vectorize/evaluate`: máscara cheap×momentum em loop vs broadcasting, Z-score transversal (`X - mean(axis=1)`), Sharpe no mesmo bar vs t+1. `eligible_for_live_trading` permanece false.
- UI `/vectorize`. Doutrina `ATOM-QUANT-1.0` tenet 6 (ponto 6 do system prompt); `analyze_quant` / `ai_proxy` / QuantMind recusam o loop.

## [Unreleased] — round 32: ETH/SOL paper stat-arb + perp feeds sem chave

### Added
- Keyless mark-candle + funding adapters in `backend/app/services/perp_feeds.py` (OKX `history-mark-price-candles` with pagination, `funding-rate` / `funding-rate-history`; Hyperliquid `candleSnapshot` / `fundingHistory`). Normalized UTC-ms OHLC plus funding rate per interval. HTTP/empty failures log a warning and return `[]`.
- `venue` on `perp_klines.fetch_mark_klines` / `fetch_eth_sol_pair` (`binance` default, `okx`, `hyperliquid`). Desk `--fetch` / `POST /api/desk/pairs/eth-sol-paper` accept the same flag.
- Accrued funding in each ETH/SOL paper leg (`monitoring.pnl_funding` vs `pnl_price`). Longs pay a positive rate.
- OKX top-of-book on `perp_collector` so the live basis scan can cover three venues.
- Apache-2.0 attribution for the hummingbot REST shapes (`NOTICE`, `third_party/hummingbot/`). The `hummingbot` package is not a dependency.
- Tests: `backend/tests/test_perp_feeds.py` with recorded JSON fixtures (no network in CI).
- Closed **paper-only** loop for one perpetual pair (`ETHUSDT` / `SOLUSDT`): data (aligned marks, documented gaps, no silent NaNs) → Engle–Granger p-gate + OU half-life + rolling z → entry `|z|>2` / exit `|z|<0.5` → max position / max drawdown / kill switch that flattens the paper book **before** any further paper fills → bid/ask fills with two-leg inventory and reconcile → PnL net of costs, gap flags, kill reason.
- Reuses `engle_granger`, `_expanding_hedge`, `_half_life` and the mean-reversion AR(1) half-life. No broker OMS, no signed exchange keys for trading. `eligible_for_live_trading` stays `false`.
- Entrypoints: `POST /api/desk/pairs/eth-sol-paper` (`demo`, caller series, or unsigned `markPriceKlines`) and `python -m app.models.stat_arb_paper --demo|--fetch`.
- Tests in `backend/tests/test_stat_arb_paper.py` (synthetic cointegrated series; no network in CI). Note: [docs/ETH-SOL-PAPER-PIPELINE.md](docs/ETH-SOL-PAPER-PIPELINE.md).
- EG gate on the warmup prefix only; vectorized causal rolling z; `{ETHUSDT, SOLUSDT}` allowlist (unlisted symbols never become a Binance proxy).

## [Unreleased] — round 31: logs JSON estruturados

### Added
- `ATOM_LOG_FORMAT=json`: uma linha JSON por log (com `request_id` e campos estruturados allowlistados) para coletores; default `text` para dev/CI. Compose prod ativa JSON.

### Not
- A metade Prometheus do PR original foi descartada no rebase: a main já tem `/api/metrics` (fail-closed com JWT) e o segundo coletor duplicaria séries com env conflitante.

## [Unreleased] — round 30: monitores de tese + calibração de intervalos

### Added
- Monitores de tese (`/api/client/monitors`, página `/cliente/monitores`): declarar operação paper com baseline simulada; cada verificação avalia o spot do oráculo contra entrada/stop/alvo/horizonte (watching→active→stopped/target_hit/expired), com alertas de proximidade, tempo, staleness e divergência. Gaps que cruzam stop e alvo resolvem no stop.
- Calibração (`POST /api/desk/calibration/coverage`): cobertura walk-forward de intervalos GBM em blocos sem sobreposição, com banda binomial de 95%.
- Migration `c59e013daef9` (`operation_monitors`, `monitor_checks`); docs em `docs/OPERATION-PROGRAM.md`.
- 24 testes novos (modelo, endpoints com pool fake, página).

### Not
- Verificações são pontuais: toques entre leituras passam despercebidos. Preenchimento assumido no nível. Cobertura passada não promete calibração futura. Paper only.

## [Unreleased] — round 29: oráculos + painel de operação (paper)

### Added
- Oráculo unificado (`/api/oracle/spot|heartbeat|chain`): arbitragem por mediana das fontes frescas, staleness por classe de ativo, flag de divergência > 50 bps, sem fallback sintético; cadeia US multi-expiry (yfinance) para calibração.
- `POST /api/desk/heston/calibrate-live`: Heston sobre cadeia viva (r/q como premissas do operador).
- `POST /api/client/simulate`: Monte Carlo GBM sobre entrada/stop/alvo — P(lucro), percentis de P&L, expected shortfall, split stop/alvo/vencimento, premissas e `what_broke` em toda resposta.
- Painel `/cliente`: card de simulação (slider de vol, distribuição, ressalvas) + card de proveniência do oráculo (preço, idade por fonte, avisos).
- 32 testes novos (oráculo, simulação, endpoints, componentes).

### Not
- Probabilidades são frequências em caminhos simulados, não certeza sobre o mercado. Paper only.

## [Unreleased] — round 28: polish visual — tema quant-terminal

### Changed
- Sistema de design: `src/theme/tokens.ts` + `tokens.css` (accent teal único, fonte mono JetBrains), `ThemeProvider` reconstruído nos tokens, `chartTheme` compartilhado nos gráficos GBM/VaR.
- Landing reescrita (desk de pesquisa, famílias de modelos, harness em camadas) com o branch de modo cliente preservado; login, diário (PageHeader/LoadingState/EmptyState) e tabelas refinados sem mudar contratos de API.
- Shell do App mantido na main (modos cliente/operador, todas as rotas); `AppShell.tsx` do PR removido como duplicata morta.

## [Unreleased] — round 27: contexto em tempo real com agentes locais

Camada de busca + agentes Ollama ao lado do arsenal. O LLM **não** escolhe preço, stop, alvo nem tamanho.

### Added
- `backend/app/services/context/`: SearXNG (se `SEARXNG_URL`), Brave/Tavily opcionais, RSS pt-BR/en, calendário Copom/FOMC/CPI/payroll, funding/OI Binance/OKX e mempool.space no BTC. Cache Redis, timeout curto, degradação silenciosa.
- Agente de notícias (`gpt-oss:20b` com tools) → JSON `{eventos_proximos, sentimento, riscos, fontes}`; Pydantic descarta sem fontes. Advogado do diabo → `{objecoes, severidade, recomendacao}`. Regras do arsenal reduzem tamanho/confiança ou recusam; **nunca** movem entrada/stop/alvo.
- Redator cita fontes (título, data, link) no texto do cliente. Diário operador: `GET /api/desk/context-audits` (Redis + `experiments` se admin/operator).
- `LLMProvider` Ollama + xAI de verdade (`/v1/responses` com `web_search`/`x_search`) + **OpenAI de verdade** (`web_search`, `gpt-5-mini`) + **Gemini de verdade** (`google-genai` v1beta, grounding Google Search, `GEMINI_MODEL=gemini-2.5-flash`). Citações obrigatórias. Stubs Anthropic/Perplexity só com `ATOM_AGENT_LLM` + chave.
- Worker pré-aquece PETR4/VALE3/ITUB4/BTC/ETH. `docker-compose.searxng.yml` e launchd opcional (`ATOM_SEARXNG=1`).
- Tetos 60/h por provedor (`ATOM_XAI_*`, `ATOM_OPENAI_*`, `ATOM_GEMINI_MAX_CALLS_PER_HOUR`), cache Redis 15 min. Provedores opcionais e independentes: um falhar não derruba os outros. Risco padrão: OpenAI se houver chave, senão Ollama.
- Termômetro: consenso ponderado **Grok (X+trends) + OpenAI (web/notícias) + Gemini (Google Search/News, pt-BR na B3)**. Dispersão alta entre fontes reduz a confiança. Peso `ATOM_SENTIMENT_WEIGHT=0.2`. Série em `sentiment_snapshots`. Custo estimado: `GET /api/desk/llm-costs`. Tela do cliente: «Clima do mercado para BTC: otimista» + 2–3 links.

### Not
- Paper only. Sem fonte = sem contexto. Nenhuma chamada cloud sem chave. Testes `@pytest.mark.ollama` / `@pytest.mark.xai` / `@pytest.mark.openai` / `@pytest.mark.gemini` são opcionais (live exige `ATOM_*_LIVE=1` + chave).

## [Unreleased] — round 26: tela única do cliente + perfil/carteira/níveis

Feedback do Mac (PR #34): o cliente via mesa, o perfil saía sempre Moderado, a carteira era só B3, BTC/ETH travavam e o stop do ETH estava incoerente.

### Changed
- Scoring de perfil: o retorno desejado vale o dobro; 1–3 anos + esperar a queda + maior retorno → **Arrojado** (não Moderado). Tabela das 27 combinações. Carteira por classe: ações B3, cripto (BTC/ETH/SOL) ou misto.
- Tela única pós-login (`/cliente`): ativo(s), horizonte, retorno desejado e tipo de operação. «Meu plano» fundido nela. Mesa, doutrina, regimes etc. só no **modo operador** (menu da conta, admin/operator). 403 no backend para analyst permanece.
- Níveis: stop = 1× vol do horizonte (teto 12%), alvo = 1,6× o stop. Tamanho fracionário em cripto (lote 0,0001/0,001/0,01). Texto ao cliente em português, sem nomes de variável.
- Cotação cripto: Binance público primeiro (BTC/ETH/SOL); yfinance com timeout. Sem dado → recusa clara, sem spinner eterno.

### Not
- Paper only. Nenhuma ordem. Sem promessa de retorno.

## [Unreleased] — round 25: operação pronta para o cliente + modo Mac

O cliente deixa de ver ~30 telas de operador. Três escolhas (ativo, instrumento, horizonte) e o arsenal monta a operação paper — ou recusa com honestidade. No Mac público, `ATOM_CLIENT_MODE=true` tranca a mesa no backend, não só no menu.

### Added
- `POST /api/client/ready-operation` e `…/paper`: orquestrador determinístico (cotação, EWMA/GARCH, Hurst, regime, planner de derivativos, gregas BS, Heston só como ilustração). LLM local (Ollama) redige o «por quê»; não escolhe a operação. Sem dado/sinal → `insufficient`, sem livro inventado.
- Tela `/cliente` (Operação pronta) e `/cliente/plano` (Meu plano, jornadas do PR #32 sem depender do merge). Landing e login no modo cliente levam a essa experiência.
- `ATOM_CLIENT_MODE`: 403 nas APIs da mesa para `analyst`; `admin`/`operator` seguem com tudo. Job de cache (`client_arsenal` + Redis) reaproveita o loop de regime.
- `ops/macos/`: launchd (backend em `127.0.0.1:$ATOM_API_PORT` com caffeinate, worker, UI `serve.py` com proxy `/api`, cloudflared). Sem token → quick tunnel; URL em `~/Library/Logs/atom/public-url.txt` (muda a cada reinício). `ATOM_VENV` reaproveita um venv existente. `SECRET_KEY` é gerado no `.env` se faltar, sem ser impresso.
- Paralelismo por env: `ATOM_COMPUTE_WORKERS`, `ATOM_IO_WORKERS`, `ATOM_DB_POOL_*`, `ATOM_TORCH_DEVICE` (mps/cpu).

### Not
- Paper only. `eligible_for_live_trading` continua falso. Sem OMS, sem ordem real, sem promessa de retorno.
- «Ativo de operação» = instrumento (à vista / opção / futuro-perp), não um segundo ticker. Futuro B3 não existe no arsenal — a tela diz isso.
- O diário `/paper-trades` permanece o único escritor; o cliente só abre um `watching`.

## [Unreleased] — round 24: frentes 1–4 — cobertura, quant, lint zero, DAST, Heston multiexpiry

### Added
- Heston multiexpiry em `calibrate`: `weighting="vega"` (vega BS na IV de mercado, normalizada), `n_restarts` com `seed`, `rmse_by_expiry`, diagnósticos de arbitragem de calendário (market e model), adaptador `quotes_from_option_chain` (shapes yfinance e `/market-data/options-chain`); `HestonCalibrateRequest` expõe `weighting`/`n_restarts`/`seed`; 7 testes novos em `test_desk.py`.
- `scripts/dast-smoke.py`, executado no job containers do CI após o smoke funcional: 5 headers de segurança, `/docs` oculto em produção, fronteira 401, 429 no login, erros sem stack trace, 413 rápido em body > 5MB, CORS sem reflexão, `/health` sem material de chave, cookie de refresh HttpOnly + SameSite.
- Testes de fluxo frontend (`PricingPage`, `BacktestingPage`, `StrategiesPage`); ratchets de cobertura (backend 64, frontend lines 18).

### Fixed
- `CSQAPage`: sizing usava 0.3 hardcoded com `position_size` (half-Kelly) calculado e ignorado — agora dimensiona pelo half-Kelly.
- `DeskLabPage`: `setResult(await fn())` com `Promise<unknown>` quebrava o `tsc` — normalização com guarda de tipo.

### Changed
- ESLint: 0 warnings (183 no round 23; zerado com remoção de imports mortos e tipagem arquivo a arquivo); `coverage/` ignorado no eslint e no gitignore.
- Docs: `README`/`WHAT-BROKE` refletem o Heston multiexpiry; `SECURITY.md` aposenta o advisory do KaTeX e zera a contagem de warnings.

### Security
- Removidas as dependências `katex`/`react-katex`/`@types/katex`: zero imports no `src`, advisory low sem fix semver — remoção em vez de upgrade.

## [Unreleased] — round 23: cliente de API tipado de ponta a ponta

`src/services/api.ts` tinha 67 warnings de `any` e nenhum contrato: payload errado só explodia em runtime (422). Agora os contratos espelham os modelos Pydantic de `backend/app/api/*`.

### Added
- Interfaces de request em `api.ts` para precificação (BS/MC/binomial/FD/IV/superfície/estratégias), risco (VaR/stress/GARCH/Heston), portfólio (fronteira/Sharpe/paridade/Black-Litterman), backtesting, Neural SDE, CAPM/Kelly/GBM (single e multi), Ibovespa, Binance Kelly, autopilot e earnings (`FinancialPeriod` com os 14 campos exatos do backend).
- Endpoints de resultado rico (desk labs, screener, autopilot) ficaram genéricos (`<T = unknown>`): cada página declara sua interface local no call site — o compilador, não o usuário, descobre divergência de schema.

### Fixed
- `BinanceDashboard`: `currentPrice` (state `number`) recebia `priceData.price` **string** da API da Binance — exibição/aritmética operavam sobre string; agora `parseFloat` explícito.

### Changed
- ESLint: 250 → 183 warnings (api.ts zerado). Estados de método/estratégia em `BacktestingPage`, `NeuralSDEPage` e `RiskPage` ganharam unions literais casadas com o `pattern=` do backend.

## [Unreleased] — round 22: segurança — rate limit atrás de proxy + pin do deploy

Revisão de segurança da pilha encontrou dois furos médios, ambos corrigidos nesta rodada.

### Fixed
- **Bypass de rate limit via `X-Forwarded-For`** (login 10/min, registro 3/h): o limiter lia a entrada **mais à esquerda** do XFF, mas o nginx usa `$proxy_add_x_forwarded_for`, que *preserva* o XFF enviado pelo cliente e anexa o IP real à direita — um atacante semeava um valor aleatório por requisição e ganhava um bucket novo a cada tentativa. `app/core/limiter.py` agora conta hops confiáveis **a partir da direita** (`ATOM_TRUST_PROXY_HOPS`, default 1 = só nginx; `docker-compose.edge.yml` já sobe o backend com 2 = Caddy + nginx), ignorando o lixo semeado à esquerda. Testes novos em `test_limiter.py`: spoof ignorado, dois hops, fallback quando o header tem menos entradas que hops.
- **Supply chain no deploy**: `appleboy/ssh-action` (única action de terceiro, roda com `DO_SSH_KEY` em produção sem gate humano) estava pinada na tag mutável `v1.0.3`; agora pinada no commit SHA `029f5b4` (# v1.0.3). Dependabot `github-actions` semanal continua atualizando o pin.
- **Compat NumPy 2 no Heston CF**: `np.trapz` foi removido no NumPy 2.0; `volatility.py` usa um shim `_trapezoid` que funciona nos dois majors (o lock continua em 1.26.x, mas o código não bloqueia mais o bump).

### Not
- A semântica antiga (leftmost) só era segura se o proxy de borda *sobrescrevesse* o XFF — nenhuma das camadas fazia isso. A contagem pela direita é o padrão `trust proxy` do Express/Rails e não exige mudança no nginx/Caddy.

## [Unreleased] — round 21: experiência do cliente (jornada do investidor)

O app tinha 30 telas de operador e nenhuma porta de entrada para quem investe. `/cliente` ("Meu plano") é essa porta: questionário de perfil → valor e prazo → cenário simulado em reais, reutilizando `capmGbmMulti` — sem endpoint novo.

### Added
- Página `/cliente` (`ClientExperiencePage`), primeira da navegação: três perguntas (prazo, reação a uma queda de 20%, objetivo) pontuam um perfil; o perfil sugerido aparece na hora, com valor inicial e prazo herdado da resposta.
- Cenário em reais: cenário típico, faixa "9 em 10" (p5–p95), pior cenário e queda máxima do caminho médio, mais trajetória média com banda e comparação dos três perfis no mesmo valor/prazo.
- Testes (3): perfil conservador para prazo curto e aversão a perda, chamada de `capmGbmMulti` com `T=5`/`n_steps=1260` para o perfil agressivo, e bloqueio de valor abaixo de R$ 100.

### Changed
- Perfis de investidor extraídos de `PerfilInvestidorPage` para `src/data/investorProfiles.ts`, importados pelas duas páginas (antes só existiam dentro da página de comparação).

### Not
- A faixa é uma mistura das quantis por ativo, não a distribuição conjunta da carteira (os ativos são simulados de forma independente) — dito na UI, não escondido.
- μ e σ são fixos por perfil, sem custos, impostos ou dividendos: cenário, não previsão. Nada é recomendação nem ordem.

## [Unreleased] — round 20: tooling — ESLint 10 (flat config)

O lint tinha parado de correr: ESLint 10 removeu o suporte a `.eslintrc.*` e o repo ainda estava no formato legacy. A migração é de formato, não de política — o conjunto de regras efetivas é o mesmo de antes.

### Changed
- `eslint.config.js` (flat) substitui `.eslintrc.cjs`, que é removido: mesmas regras (`eslint:recommended`, `@typescript-eslint/recommended`, `react-hooks` clássico, `react-refresh/only-export-components`), com `no-undef` desligado em TS (o `tsc` já cobre) e `backend/`, `research/` e `.venv` ignorados.
- Dependências: `eslint` 8 → 10, `@typescript-eslint/*` 7 → 8, `eslint-plugin-react-hooks` 4 → 7, `eslint-plugin-react-refresh` 0.4 → 0.5, `typescript` 5.2 → 5.9; entram `@eslint/js` e `globals`.
- Script `lint` sem `--ext ts,tsx` (a flag desapareceu no ESLint 9+); `src/services/api.ts` perde a diretiva `no-constant-condition`, obsoleta porque `while (true)` passou a ser aceito por omissão.

### Not
- As 14 regras novas do `react-hooks` v7 (React Compiler) não foram adotadas: medidas, custam 17 erros no código atual (14 `set-state-in-effect`, 3 `purity`). Fica como tarefa à parte.

## [Unreleased] — round 19: mesa de operações (cockpit do operador)

Operar deixou de ser caçar em 13 páginas: a Mesa de operações junta o que exige atenção hoje (bandas de saída vs último preço registrado, prazos, alertas, risco reservado) e uma entrada assistida (mercado → ativo → tese → livro declarado → planos → acompanhar).

### Added
- `GET /api/paper-trades/operations` — estado do operador em uma ida: bandas de plano (gatilho/invalidação/alvo), entrada preenchida (débito), último mark (PnL estimado, alertas), risco reservado e orçamento por plano, via LATERAL joins (sem N+1). O diário `/paper-trades/{id}` permanece o único escritor e registro imutável.
- Página `/operations` (`OperationsPage`), primeira da navegação: cartões "Agora" (aguardando gatilho com validade expirada destacada; abertas com barra de banda invalidação→alvo e countdown do prazo), agregado (abertas/aguardando/risco reservado), chip de regime com kill switch.
- Entrada assistida em 4 passos sem import de arquivo: ativo + cotação (brapi) → tese (direção, gatilho, invalidação, alvo, prazo, calendário) → livro de opções **declarado pelo operador** (tabela inline; o ATOM nunca inventa liquidez — o `options-chain` automático é BS/OpenBB e não serve de livro) → planos condicionais → acompanhar.
- Testes: ciclo completo do estado (watching→open→mark→invalidação) + fronteira de usuário em `test_paper_trades.py`.

### Not
- O diário continua o único escritor das operações em curso: entrada/mark/close continuam no `/paper-trades` (deep links na mesa). Cotações das pernas seguem declaradas pelo operador; nada envia ordens.

## [Unreleased] — round 18: observabilidade de produção

Sem métrica não há operação: `/api/metrics` expõe o processo em formato Prometheus, fail-closed (JWT) por default, com cardinalidade limitada (handler do endpoint como label — query string e id de recurso nunca viram label).

### Added
- `GET /api/metrics` — expo Prom: contador `atom_http_requests_total{method,handler,status}`, histograma `atom_http_request_duration_seconds{method,handler}` e gauges do pool asyncpg (`atom_db_pool_size{state=total|idle|used}`); o scrape jamais abre conexões (lê o pool existente). Label = handler do endpoint (cardinalidade limitada; esta FastAPI aninha prefixos, então path de rota não serve como label).
- `ATOM_METRICS_PUBLIC=false` (default): exige JWT; `true` libera o scrape apenas em rede confiável (no compose prod o backend é internal-only).
- Dependabot semanal para pip/npm/github-actions com grouping minor+patch (`.github/dependabot.yml`).

## [Unreleased] — round 17: maximizadora de erros / Ledoit–Wolf

A GMV analítica `w* = Σ⁻¹ 1 / (1' Σ⁻¹ 1)` inverte o ruído da covariância amostral. Autovalores pequenos (Marchenko–Pastur) viram pesos gigantes e giro. A mesa encolhe antes de inverter.

### Added
- Lab `POST /api/desk/error-maximizer/evaluate` e UI `/error-maximizer`: painel unifatorial sintético, GMV amostral vs Ledoit–Wolf (alvo de correlação constante, α* analítico), espectro vs bulk MP, vol OOS e turnover. `eligible_for_live_trading` permanece false.
- `app.models.covariance.ledoit_wolf_constant_correlation`. `PortfolioOptimizer(..., shrinkage="ledoit_wolf")` é opt-in; o default continua amostra.
- Doutrina ponto 5 / tenet `/error-maximizer` em todo `compose_system`. QuantMind `extra_instructions` pede encolhimento antes de inverter Σ.

## [Unreleased] — health público sem trechos de chave; JBS BDR

### Changed
- `GET /api/health` volta a informar app/versão/banco/cache e se brapi e provedores de IA estão configurados, **somente como booleanos**. O mask antigo `key[:4]...key[-4:]` (Anthropic/OpenAI/Perplexity/Gemini) não retorna. Falha de banco continua 503 com `{"status":"unavailable"}`.
- Universo Ibovespa: `JBSS3` → `JBSS32` (BDR da JBS N.V. na B3 desde 2025-06-09). Confirmado via Yahoo Finance chart `JBSS32.SA` (SAO, preço ao vivo). Tickers sem dados no yfinance são pulados com um único warning; o ERROR repetido "possibly delisted" é filtrado.
- Logs de Redis não incluem senha da URL.
- `atom.service` (agora em `ops/systemd/atom.service`) faz `up -d --no-build` no boot. Rebuild de imagens (torch/CUDA) fica em `scripts/deploy.sh`. Evita `failed (Result: timeout)` após reboot quando o `--build` passava de `TimeoutStartSec`.
- Auditoria de dependências (CVEs publicados depois do último CI verde em `main`, 2026-09-16): PyJWT 2.15.1, urllib3 2.8.0, certifi 2026.10.23, filelock 4.2.9, pyasn1 0.6.5, setuptools 84.2.1; npm `audit fix` (vite 7.3.7, source-map-js, undici) + override de `minimatch` 11.0.4. CI Node pinado em 22.22.

## [Unreleased] — round 16: Black-Litterman com pesos de mercado reais

### Changed
- `black_litterman` aceita `market_weights` opcionais (dict por ativo ou sequência alinhada a `asset_names`): o prior de equilíbrio (π = δ·Σ·w) agora ancora-se em capitalizações reais em vez do arbitrário `1/N`. Validação rejeita pesos negativos/zero/comprimento errado; `market_cap_weights` é exposto na resposta. **Fallback seguro para equal-weighted quando omitido** — comportamento legado preservado.
- `POST /api/portfolio/black-litterman` repassa `market_weights` opcionalmente.

## [Unreleased] — round 15: sessão com refresh token HttpOnly

Mover a sessão do JWT de localStorage (exfiltrável por XSS) para um **access token de vida curta em memória** + um **refresh token opaco em cookie HttpOnly (SameSite=Lax, Secure em prod)**, com **rotação** e **revogação**.

### Added
- `refresh_tokens` table (alembic `f8b98626115a`) — só o hash sha256 do token é persistido; `used_at`/`replaced_by_token_hash`/`revoked_at` habilitam rotação e revogação explícita.
- `POST /api/auth/login` agora define o cookie HttpOnly e devolve um access token curto (`ACCESS_TOKEN_EXPIRE_MINUTES`, default 30).
- `POST /api/auth/refresh` — rotaciona o cookie e devolve um access novo; reuso de token (sinal de roubo) **revoga toda a família** do usuário.
- `POST /api/auth/logout` — revoga o refresh token e limpa o cookie.
- Front-end: `AuthContext`/`api.ts` sem localStorage — access token em memória, **refresh automático no 401** (com promise única para evitar rajadas), restauração de sessão via `/auth/refresh` no load.

## [Unreleased] — round 14: doutrina da mesa (treino do modelo)

Não é fine-tune de pesos. Os laboratórios (maldição do vencedor, teste sequencial, preço × retorno, regime, `/ml`) são o currículo; `compose_system` injeta a constituição em todo `complete()`.

### Added
- `backend/app/core/quant_doctrine.py` (`ATOM-QUANT-1.0`): system prompt permanente + tenets com labs. Todo provider em `ai_factory` prefixa a doutrina; `ai_proxy` e `options_api` (bypass da factory) também.
- `GET /api/desk/doctrine` e `GET /api/ml/policy` passam a expor `doctrine_version` e os tenets.
- QuantMind `extra_instructions`: alvo = retorno/regime, relógio sequencial, DSR, K-Fold shuffled inválido.
- UI `/quant-doctrine`. `eligible_for_live_trading` permanece false.

## [Unreleased] — round 13: price is a bad target

### Added
- PETR4 vs BTC on the *same* log-return path (`POST /api/desk/target-choice/evaluate`): R$500 is a different percent, prices fail a unit-root screen, walk-forward Ridge on P_{t+1} prints a fake R² while r_{t+1} and the next vol-regime do not. `eligible_for_live_trading` stays false.
- UI `/target-choice`. Laboratório Quant already labels t+1→t+2 returns; the page makes the scale/stationarity reason visible.

## [Unreleased] — round 12: sequential forward test

### Added
- Locked-spec sequential SMA vs mined TA vs expanding walk-forward (`POST /api/desk/forward-test/evaluate`). Signal at close t uses only prices[0:t]; PnL is the next return. Same-bar scoring is shown as a leak.
- UI `/forward-test`: today's frozen-spec signal (to be scored by a price that does not exist yet), equity of the four clocks, DSR of the mined champion. `eligible_for_live_trading` stays false.

## [Unreleased] — round 11: winner's curse / Deflated Sharpe

### Added
- Zero-edge lottery (`POST /api/desk/winners-curse/simulate`): N iid Gaussian strategies, true E[r]=0, pick the in-sample Sharpe champion, settle out-of-sample. Expected max ≈ σ_SR · √(2 ln N).
- Deflated Sharpe Ratio (`POST /api/desk/winners-curse/deflate`): Bailey & López de Prado DSR = Φ((SR̂ − SR*)/σ̂). Ask how many candidates the print beat before risking capital.
- UI `/winners-curse`: IS×OOS scatter, y=x, hollow naïve-replay circle, live trading stays false.

## [Unreleased] — round 10: live regime books, 4h job, paper flatten, holdout

### Added
- Live public books (`POST /api/desk/regime/live`): Yahoo SPY/QQQ/IWM/EFA/TLT, ^VIX, ^VIX3M, ^IRX/^TNX, FRED HY OAS. Tests inject fetchers; no network in CI.
- 4-hour asyncio job when `ATOM_REGIME_JOB=1` (off in `ATOM_ENV=test`). Optional `ATOM_REGIME_KILL_OWNER` flattens that user's open paper trades on crisis.
- Paper kill switch: `flatten_open_trades` closes simulated positions at last mark. Broker execute stays HTTP 410.
- `P(regime)` softmax from percentile z-scores; walk-forward holdout (predict on `data[:t]`, label next 10 days). Hurst lookback 126 with 5-window smoothing.

## [Unreleased] — round 9: regime classifier (research kill switch)

### Added
- Six-signal regime snapshot (`POST /api/desk/regime/evaluate`): Hurst, VIX term structure, RV−IV, cross-asset correlation, credit spreads, rates curve slope. Each is flagged on a 90-day percentile gate; the label is trending / mean-reverting / high_vol / crisis.
- Strategy mapping + half-Kelly resize recommendations, written as `docs/strategy/*.md` context files.
- Research kill switch: crisis arms `research_risk_off` and flattens tagged strategies. `POST /api/desk/regime/execute` is HTTP 410 — no broker.
- UI at `/regime` with calm / trending / crisis synthetic books.

## [Unreleased] — round 8: security review (Fase 3, part 1)

Read-through of auth, RBAC, and injection surface rather than a fix-everything
pass — most of what this looked for was already solid (parameterized asyncpg
queries throughout, every owner-scoped query keys off the JWT-derived owner
rather than a client-supplied field, timing-safe login via a dummy bcrypt
hash, JWT algorithm pinned + placeholder-secret rejection, per-endpoint rate
limits already tuned on the newer desk.py routes, dependency audits already
wired into CI). One real gap found and closed:

### Added
- `Content-Security-Policy` header on `docker/nginx.conf`: `default-src 'self'`, `script-src 'self'`, `connect-src 'self'` (the frontend only ever calls same-origin `/api/`, confirmed by reading every `fetch()` call site), Google Fonts allowed for `style-src`/`font-src`, `frame-ancestors 'none'` (clickjacking, redundant with the existing `X-Frame-Options: DENY` but the modern equivalent). No `dangerouslySetInnerHTML` anywhere in the frontend, so this is defense-in-depth rather than a fix for a known injection point. Verified against a live app rather than reasoned about in the abstract: registered a real user, logged in, and drove the derivatives desk (heavy MUI forms) and the Ibovespa dashboard (recharts, icon-heavy cards) through the browser with the policy active — zero violations — before writing it into nginx.

### Notes
- Flagged separately (not fixed here): `docker/nginx-local.conf`, `atom-frontend.service`, `atom-backend.service`, and `ops/systemd/atom-*.service` look like a legacy bare-metal deploy path (one hardcodes `/home/exp/Downloads/ATOM/dist`) that isn't referenced anywhere in `docs/PRODUCTION.md`'s Docker-based flow. Spun off as its own follow-up rather than deleting anything without confirming it's actually dead first.
- Next in Fase 3: dependency audit results review (pip-audit/npm audit already run in CI — worth reading what they currently report, not just confirming they run) and a closer look at token-revocation limits: deactivating an account does immediately invalidate its tokens (confirmed — `get_user_by_username` filters `is_active = TRUE`, so `get_current_user` rejects it), but there's no way to revoke one specific leaked token without deactivating the whole account, and no refresh-token rotation — worth deciding if that's acceptable at pilot scale or worth a token-version/blocklist column.

## [Unreleased] — round 7: closing out Fase 1 (real infra provisioning)

The Postgres migration itself (round 3) ported schema and code; this round
closes the operational gaps that were left pointing at the old SQLite-era
setup — found by reading the deploy/provisioning scripts end to end rather
than just the app code.

### Fixed
- `scripts/deploy.sh`'s pre-deploy backup step still ran the *old SQLite* backup one-liner (`sqlite3.connect("file:/data/atom_reports.db...")`) — since round 3, there is no `/data` SQLite file and the backend container has no `/data` volume at all, so every deploy's backup step would have failed outright the first time it actually ran against a live backend. Replaced with `python -m app.db.maintenance backup` (pg_dump) run inside the container, then copied out to `$APP_DIR/backups/` on the host (mode 600) — the container's own filesystem doesn't survive `compose up` replacing it.
- `backend/Dockerfile` never installed `postgresql-client` — `pg_dump`/`pg_restore` (added in round 3) were missing from the actual production image the whole time. CI's backup/restore test passed anyway because it installs `postgresql-client` on the *runner*, not inside the image, so this went undetected. Also dropped the dead `mkdir -p /data` (leftover from the SQLite volume, unused by any service since round 3).
- `scripts/setup-server.sh`'s generated `.env.prod` template never had an `ATOM_DATABASE_URL` line — following it literally produced a production env file with no database configured at all. Added it (with a `REPLACE_WITH_...` placeholder, matching `.env.example`'s convention) plus `SENTRY_DSN`, and added a migrations step to the script's own "next steps" output so `alembic upgrade head` isn't skipped on a fresh host.

### Added
- `scripts/provision-digitalocean.sh`: `doctl`-based provisioning for a managed Postgres cluster (`postgres` subcommand — cluster, database, user, and prints the resulting `ATOM_DATABASE_URL`) and a staging droplet (`staging` subcommand, reuses `setup-server.sh` for the actual host setup). Idempotent — re-running with the same names reuses existing resources instead of creating duplicates. Requires `doctl auth init` and `jq`; creates real, billed DigitalOcean resources, so it prompts for confirmation unless `--yes` is passed, and is never invoked by CI or any other script. Every `doctl` flag used was checked against `doctl <cmd> --help` locally (this environment had no credentials or network access to actually provision anything, so the JSON-parsing logic was instead verified against hand-built fixtures matching doctl's documented output shape).
- `docs/PRODUCTION.md`: new "Staging" section (same compose and setup script, separate droplet and Postgres cluster from production) and a "Segredos" section explaining, explicitly, why this pilot uses a `.env.prod` file rather than a dedicated secrets vault (Vault, AWS Secrets Manager, ...) — single-host, one operator, no rotation requirement the file doesn't already cover; a vault would be an operational dependency without a problem it solves yet at this scale.

### Notes
- This closes every code-side and documentation-side gap in Fase 1. What remains is provisioning itself — actually running `scripts/provision-digitalocean.sh` against a real account — which needs a human with billing authority and DigitalOcean credentials, not something to do from inside this repo.

## [Unreleased] — round 6: observability foundations (Fase 2)

### Added
- `backend/app/core/observability.py`: per-request `X-Request-ID` (middleware, honors an inbound id from a proxy/client or generates a UUID) threaded through every log line of that request via a `contextvars`-backed logging filter — attached at the handler level so it applies to every module's logger, not just the ones that opt in. Verified against a real request: a forced DB-outage 503 shows the same request id on the client response header and on the server's `ERROR ... Database readiness failed` log line.
- Optional Sentry error tracking (`sentry-sdk[fastapi]`), gated entirely on `SENTRY_DSN` — unset (the default in dev/CI/`.env.example`) means `init_sentry()` is a no-op and nothing about the app's behavior changes. `SENTRY_TRACES_SAMPLE_RATE` defaults to `0.0`: this adds error capture, not performance tracing, which isn't worth the event volume at pilot scale yet.
- `docs/PRODUCTION.md` updated: request-id correlation and Sentry documented under "Controles implementados" and "Validação e limites".

### Notes
- Deliberately did not add structured (JSON) logging or a metrics/Prometheus endpoint in this round — the request-id + Sentry combination covers the concrete gap (an operator today has no way to trace one request's story or get paged on an unhandled exception); log-shipping/metrics infrastructure is a decision for whoever stands up the real observability stack, not something to guess at from this repo alone.

## [Unreleased] — round 5: Heston smile, Johansen, live books, EDGAR

### Added
- **Heston smile calibration** (`POST /api/desk/heston/calibrate`) — least-squares on European prices; payload includes smile IV dump and unidentified-parameter `what_broke`.
- **Johansen trace test** (`POST /api/desk/pairs/johansen`); pairs backtest now also reports rank when the sample is long enough.
- **Live unsigned perp mids** (`GET /api/desk/perp-arb/live`) — Binance USDM bookTicker + Hyperliquid L2; no keys, no orders.
- **SEC EDGAR Form 4 pull** (`POST /api/desk/insider-clusters/edgar`) — open-market P/S only; requires `ATOM_SEC_USER_AGENT` with a contact email.
- Desk Lab tabs for calibration, Johansen, live perps, and EDGAR ticker lookup.

## [Unreleased] — round 4: desk math, papers, and production hygiene

### Fixed
- **EVT CVaR** now uses McNeil `(VaR + σ − ξu)/(1−ξ)`; GPD `n_total` is the full loss sample so zeta is not overstated.
- **Parametric VaR** scales the mean by `h` and vol by `√h`; historical multi-day VaR uses overlapping compounded returns; Student-t CVaR is the t expected-shortfall formula, not `1.1×VaR`.
- **Heston `price_option`** uses `n_steps = round(252·T)` instead of a hardcoded 252-step grid of `dt=T/252`; Europeans also have a characteristic-function pricer.
- **GARCH** optimizer no longer floors `β` at 0.5; **EWMA** includes the latest return; **Sortino** uses downside deviation.
- JWT stream, Ibovespa Excel export, and Binance Kelly now send auth / capital correctly; futures-account polling (410) is gone.
- Alpha engine expected returns no longer peek at the held-out last row.
- Placeholder `SECRET_KEY` values are rejected; rate limits key off the JWT subject; AI screener is 2/hour and defaults to 6 tickers.

### Added
- Desk papers at `/api/desk` and `/desk`: Heston CF, Engle–Granger pairs, Avellaneda–Stoikov, Fama–French 5, mean-reversion scanner, perp basis calculator, insider clusters. Each payload includes `what_broke`.
- `docs/WHAT-BROKE.md` — formula bugs and remaining theatre, written the way a reviewer actually reads a quant repo.

## [Unreleased]

### Fixed
- `package.json` name corrected from a leftover placeholder (`quantitative-finance-econophysics-guide`) to `atom-finance`.
- README "Tech Stack", "Configuration", "Project Structure", and "API" sections rewritten to match the actual codebase (SQLite, not PostgreSQL/MongoDB; no `/api/reports/pdf`; accurate module/router list).
- `.env.example` no longer documents a `DATABASE_URL`/`POSTGRES_PASSWORD` pair for a Postgres service that isn't part of any compose stack; replaced with the actual `ATOM_DB_PATH` (SQLite) setting.
- `backend/Dockerfile`: the non-root user is now created and applied via `USER` before `CMD`/`EXPOSE`, and copied app files are `chown`'d to that user.
- ESLint: `@typescript-eslint/no-explicit-any` and `@typescript-eslint/no-unused-vars` re-enabled as `warn` (were silently `off`); `npm run lint` now runs in CI.
- CI: backend test step now enforces a coverage floor (`--cov-fail-under=40`) instead of measuring nothing.

### Removed
- Dead backend dependencies with no import anywhere in `backend/`: `motor`, `pymongo` (no Mongo usage), `passlib` (bcrypt used directly), `sqlalchemy`, `asyncpg` (storage is stdlib `sqlite3`), `celery`, `spacy`, `matplotlib`, `reportlab`, `safetensors`, `websockets`, `aiohttp`, `statsmodels`, `arch`. `backend/requirements.lock` regenerated and the full test suite re-verified against a clean install.

### Added
- `LICENSE` (MIT) — referenced by the README but previously missing from the repo.
- `CONTRIBUTING.md` — local setup, pre-PR checklist, lockfile regeneration steps.
- CI badges in the README.

## [Unreleased] — round 2

### Fixed
- **`app/api/ai_report.py`**: `HTTPException` was used but never imported — any error in `/api/reports/ticker-financials/{ticker}` crashed with an unhandled `NameError` (500 with no useful detail) instead of a proper 404/500 response.
- **`app/models/volatility.py`**: `HestonModel.price_option` ran a full, discarded Monte Carlo simulation (up to 50k paths × 252 steps) before re-simulating the same thing manually — doubling the cost of every Heston pricing call for no reason. Removed the dead call.
- **`docker-compose.yml`**: removed unused Postgres and MongoDB services (backend uses stdlib `sqlite3`, never touches either) and fixed a real bug where the dev container's SQLite file was written outside the mounted volume (`ATOM_DB_PATH` was unset), so data silently vanished on every container restart.
- **19 `zip()` calls** across `portfolio.py`, `research_validation.py`, `ml_models.py`, `ibovespa.py`, and others now use `strict=True` — previously, mismatched-length inputs would silently truncate instead of raising, which is a real risk in code producing risk/return numbers.
- **15 exception re-raises** (`app/core/ai_factory.py`, `app/api/ai_proxy.py`, `ai_report.py`, `copulas.py`, `evt.py`) now chain with `from e`, preserving the original traceback instead of hiding it.
- **`app/services/data_fetcher.py`**: `df["inTheMoney"] == False` replaced with the correct pandas idiom `~df["inTheMoney"]` (the literal `== False` happened to work, but ruff's generic "use `not x`" suggestion would have broken on a pandas Series — used the vectorized form instead).
- Frontend: initial JS bundle cut from 1.54 MB to 432 KB (gzip: 452 KB → 141 KB) by lazy-loading every page route (`React.lazy` + `Suspense`) instead of bundling all 30+ pages eagerly.

### Added
- `backend/pyproject.toml` — ruff configuration (`E`, `F`, `I`, `B`, `UP` rule sets); wired into CI as a blocking step. Fixed ~530 findings (355 auto-fixed: unused imports, import sorting, modern type-hint syntax; the rest by hand).
- Frontend test infrastructure (Vitest + Testing Library, previously zero tests): `AuthContext.test.tsx` (5 tests covering login/logout/session-restore) and `App.test.tsx` (4 routing smoke tests, including a regression guard for the lazy-loading change above). Wired into CI (`npm test`).
- 6 unused-variable findings in quant/agent code (`copulas.py`, `investment_agents.py`, `options_agent.py`, `ai_report.py`) were deliberately left as `# noqa` with `TODO` comments rather than guessed at — they need domain review, not a mechanical fix. Tracked as a follow-up.

### Notes
- Two ruff autofixes were reverted after breaking tests: removing an import that looked unused but was actually a pytest fixture re-import (`tests/test_source_quality.py`), and removing `OptionsExpert` from `options_api.py`, which is a live `unittest.mock.patch()` target proving the retired `/scan` endpoint no longer calls the old model. Both are static-analysis blind spots worth remembering before trusting another autofix pass on this codebase.

## [Unreleased] — round 3: SQLite → PostgreSQL

Fase 1 of the enterprise roadmap. Storage is now PostgreSQL end to end — `ATOM_DB_PATH` is gone, replaced by `ATOM_DATABASE_URL`; schema lives in versioned Alembic migrations (`backend/alembic/versions/`) instead of ad hoc `CREATE TABLE IF NOT EXISTS` calls scattered across route files. Preceded by a time-boxed spike (`docs/POSTGRES-MIGRATION-SPIKE.md`) that validated the approach and estimated the effort before this was committed to.

### Changed
- `app/db/database.py`, `app/db/experiments.py`, and the DB-touching parts of `app/api/{derivatives,market_sources,paper_trades}.py` rewritten from sync `sqlite3` to async `asyncpg` (no ORM — matches the project's existing anti-ORM stance). Every call site that used `asyncio.to_thread(...)` to bridge the old sync DB calls into async route handlers had that wrapper removed; `get_current_user` (used as a dependency on almost every route) is now `async def`.
- `app/core/runtime.py`: removed the `fcntl`-based single-process file lock — it existed only because SQLite can't safely take concurrent writers from multiple processes, a constraint Postgres doesn't have. The crash-recovery logic (mark orphaned `running` experiments as `failed` on startup) stays, with a docstring warning that it isn't yet safe for multiple workers/replicas (a Fase 4 concern, not this one).
- `app/api/paper_trades.py`'s locking: SQLite's `BEGIN IMMEDIATE` (a global write lock) is replaced by a Postgres advisory transaction lock scoped to the owner (`pg_advisory_xact_lock(hashtext(owner))`) — serializes one owner's concurrent writes (what the aggregate risk-budget check needs) without blocking unrelated owners against each other, which the old global lock did unnecessarily.
- `app/db/maintenance.py`: the SQLite-only `sqlite3.Connection.backup()` CLI is replaced by thin `pg_dump`/`pg_restore` wrappers. Documented that a managed Postgres provider's own automated backups (daily + PITR) should be the primary recovery mechanism — these commands are for ad hoc snapshots, not routine backup.
- `scripts/backup-offsite.py`: the restic-backed offsite backup pipeline now dumps Postgres (`pg_dump --format=custom`) instead of copying a SQLite file.
- `docker-compose.yml` (dev): added a `postgres` service back (removed as "dead" in round 1 — now genuinely load-bearing).
- `docker-compose.prod.yml`: deliberately does *not* run its own Postgres — `ATOM_DATABASE_URL` is now a required env var, expected to point at a managed instance. Added a `postgres` service behind a `ci` profile, used only by the CI container smoke test.
- CI (`backend` job): added a Postgres service container, `alembic upgrade head` before the test run, and `postgresql-client` (for the pg_dump/pg_restore test). CI (`containers` job): starts the stack with `--profile ci`, runs migrations against the throwaway Postgres before the smoke test.
- Docs (`PRODUCTION.md`, `PILOT-DEPLOYMENT.md`, `PRODUCT-PILOT.md`, `DATA-INTEGRATIONS.md`, README, `.env.example`, `CONTRIBUTING.md`) updated wherever they described SQLite-specific operational behavior (single-writer lock, WAL, file-path backups) that no longer applies.

### Fixed (found while migrating, not pre-existing SQLite bugs)
- `main.py`'s `/api/health` called the now-async `readiness()` without `await` — the coroutine was created and silently discarded, so the health check could never actually detect a database outage.
- `app/api/derivatives.py` and `app/api/market_sources.py` passed ISO-format *strings* (`datetime.now(UTC).isoformat()`) for `created_at`/`fetched_at` into columns that are now real `TIMESTAMPTZ`; asyncpg rejects that outright (`invalid input ... expected a datetime.date or datetime.datetime instance, got 'str'`). Parsed with `datetime.fromisoformat(...)` before binding.
- `app/db/postgres.py`'s pool is now loop-aware: a `TestClient(app)` used without `with` (several existing tests do this) starts a fresh event loop per call, and asyncpg pools are bound to the loop that created them — reusing one from a dead loop raised `RuntimeError: ... attached to a different loop`. `get_pool()` now detects the loop changed and transparently creates a fresh pool instead of handing back a stale one.
- 3 `sum()` calls in `paper_trades.py` (fees, cash, debit) already had `start=D(0)` from round 2's Decimal fix — ported as-is, and confirmed still necessary: without it, an empty fills list would produce int `0` instead of `Decimal(0)` and crash `.quantize()` downstream.

### Added
- Test isolation: since tests now share one real Postgres instead of each getting an implicit fresh SQLite file, an autouse fixture (`backend/tests/conftest.py`) truncates every table before each test. Uses a standalone connection rather than the app's shared pool, specifically to avoid the loop-mismatch issue above.
- `docs/POSTGRES-MIGRATION-SPIKE.md` findings carried through: the copula/EVT-style "attribute set in `fit()`, used unguarded elsewhere" pattern doesn't apply here, but the DDL-transactionality gotcha documented there recurred verbatim in `readiness()`'s real port and is fixed the same way (`CREATE TABLE` commits on its own, separate from the transaction that gets rolled back).
- `backend/app/db/migrate_legacy_sqlite.py`: one-time data migration for any pre-cutover `atom_reports.db` — copies `users`, `reports`, `experiments`, `experiment_reviews` into the new Postgres schema (the other four tables added by this round never existed in SQLite, so there's nothing to carry over for them). Runs inside one transaction, refuses to run against a target that already has rows unless `--force`, and supports `--dry-run`. Verified end to end against a throwaway Postgres container using the project's real dev `atom_reports.db` (2 experiment rows; no users/reports had been created yet).
