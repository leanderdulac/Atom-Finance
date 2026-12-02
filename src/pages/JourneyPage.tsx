import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Alert, Box, Button, Card, CardContent, Chip, Stack, Typography } from '@mui/material';
import EmptyState from '../components/EmptyState';
import LoadingState from '../components/LoadingState';
import { api, type MonitorSummary } from '../services/api';
import type { OperatorTrade } from '../types/paperTrading';

const PAPER_PT: Record<string, string> = {
  watching: 'Aguardando gatilho', open: 'Aberta', closed: 'Encerrada', cancelled: 'Cancelada',
};
const MONITOR_PT: Record<string, string> = {
  watching: 'Aguardando entrada', active: 'Ativa', stopped: 'Stop tocado',
  target_hit: 'Alvo tocado', expired: 'Vencida',
};
const brl = (n: number) => n.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
const day = (iso: string) => new Date(iso).toLocaleDateString('pt-BR');

type Entry = {
  key: string; kind: 'paper' | 'monitor'; monitorId?: string; at: string; ticker: string; up: boolean;
  state: string; detail: string; alerts: string[];
};

function fromPaper(t: OperatorTrade): Entry {
  const parts = [`gatilho ${t.entry.trigger}`, `invalidação ${t.exit.invalidation}`, `alvo ${t.exit.target}`];
  if (t.last?.net_pnl_brl != null) parts.push(`resultado marcado ${brl(t.last.net_pnl_brl)}`);
  return {
    key: `p-${t.id}`, kind: 'paper', at: t.created_at, ticker: t.ticker, up: t.direction === 'long_bias',
    state: PAPER_PT[t.status] || t.status, detail: parts.join(' · '), alerts: t.last?.alerts ?? [],
  };
}

function fromMonitor(m: MonitorSummary): Entry {
  const parts = [`entrada ${m.entry}`, `stop ${m.stop}`, `alvo ${m.target}`];
  if (m.last_spot != null) parts.push(`último preço ${m.last_spot}`);
  return {
    key: `m-${m.id}`, kind: 'monitor', monitorId: m.id, at: m.declared_at, ticker: m.ticker, up: m.direction === 'long',
    state: MONITOR_PT[m.state] || m.state, detail: parts.join(' · '), alerts: [],
  };
}

export default function JourneyPage() {
  const navigate = useNavigate();
  const [loading, setLoading] = useState(true);
  const [errors, setErrors] = useState<string[]>([]);
  const [trades, setTrades] = useState<OperatorTrade[]>([]);
  const [monitors, setMonitors] = useState<MonitorSummary[]>([]);
  const [reserved, setReserved] = useState<number | null>(null);

  useEffect(() => {
    let alive = true;
    Promise.allSettled([api.clientPaperOperations(), api.monitorsList()]).then(([paper, mon]) => {
      if (!alive) return;
      const errs: string[] = [];
      if (paper.status === 'fulfilled') {
        setTrades(paper.value.trades);
        setReserved(paper.value.aggregate.reserved_risk_brl);
      } else errs.push('Não foi possível carregar o diário paper.');
      if (mon.status === 'fulfilled') setMonitors(mon.value.monitors);
      else errs.push('Não foi possível carregar os monitores.');
      setErrors(errs);
      setLoading(false);
    });
    return () => { alive = false; };
  }, []);

  const entries = useMemo(
    () => [...trades.map(fromPaper), ...monitors.map(fromMonitor)]
      .sort((a, b) => b.at.localeCompare(a.at)),
    [trades, monitors],
  );
  const waiting = trades.filter((t) => t.status === 'watching').length
    + monitors.filter((m) => m.state === 'watching').length;
  const running = trades.filter((t) => t.status === 'open').length
    + monitors.filter((m) => m.state === 'active').length;

  if (loading) return <LoadingState />;

  return (
    <Box sx={{ maxWidth: 1000, mx: 'auto' }}>
      <Chip label="Cliente · simulação paper · sem ordens reais" size="small" />
      <Typography variant="h4" component="h1" sx={{ mt: 2, fontWeight: 750, letterSpacing: '-0.03em' }}>
        Minha jornada
      </Typography>
      <Typography color="text.secondary" sx={{ mt: 1, mb: 3 }}>
        Tudo o que você montou, registrou no diário paper e está acompanhando, numa linha do tempo só.
        Nada aqui foi enviado a uma corretora.
      </Typography>
      {errors.map((e) => <Alert key={e} severity="warning" sx={{ mb: 2 }}>{e}</Alert>)}

      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(3, 1fr)' }, gap: 2, mb: 3 }}>
        <Card><CardContent>
          <Typography variant="overline" color="text.secondary">Aguardando</Typography>
          <Typography variant="h5">{waiting}</Typography>
        </CardContent></Card>
        <Card><CardContent>
          <Typography variant="overline" color="text.secondary">Em andamento</Typography>
          <Typography variant="h5">{running}</Typography>
        </CardContent></Card>
        <Card><CardContent>
          <Typography variant="overline" color="text.secondary">Risco reservado (paper)</Typography>
          <Typography variant="h5">{reserved != null ? brl(reserved) : '—'}</Typography>
        </CardContent></Card>
      </Box>

      {entries.length === 0 && !errors.length ? (
        <EmptyState
          title="Sua jornada começa por uma operação"
          description="Monte uma operação pronta e registre no diário paper ou acompanhe com um monitor. Ela aparece aqui."
          actionLabel="Montar operação"
          onAction={() => navigate('/cliente')}
        />
      ) : (
        <Stack spacing={1.5}>
          {entries.map((e) => (
            <Card key={e.key} variant="outlined">
              <CardContent>
                <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
                  <Typography fontWeight={700}>{e.ticker}</Typography>
                  <Chip size="small" label={e.up ? 'Alta' : 'Baixa'} />
                  <Chip size="small" variant="outlined" label={e.kind === 'paper' ? 'Diário paper' : 'Monitor'} />
                  <Chip size="small" color="primary" label={e.state} />
                  <Box sx={{ flexGrow: 1 }} />
                  <Typography variant="caption" color="text.secondary">{day(e.at)}</Typography>
                </Stack>
                <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>{e.detail}</Typography>
                {e.alerts.map((a) => <Alert key={a} severity="warning" sx={{ mt: 1 }}>{a}</Alert>)}
                {e.kind === 'monitor' && e.monitorId && (
                  <Button
                    size="small"
                    sx={{ mt: 1 }}
                    onClick={() => navigate(`/cliente/monitores?id=${encodeURIComponent(e.monitorId!)}`)}
                  >
                    Abrir monitor
                  </Button>
                )}
              </CardContent>
            </Card>
          ))}
        </Stack>
      )}
      <Stack direction="row" spacing={1} sx={{ mt: 3 }}>
        <Button variant="outlined" onClick={() => navigate('/cliente')}>Nova operação</Button>
        <Button variant="outlined" onClick={() => navigate('/cliente/monitores')}>Meus monitores</Button>
      </Stack>
    </Box>
  );
}
