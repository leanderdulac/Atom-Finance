import { useEffect, useState } from 'react';
import {
  Alert, Box, Button, Card, CardContent, Chip, CircularProgress, Collapse,
  FormControlLabel, Grid, Stack, Switch, TextField, ToggleButton,
  ToggleButtonGroup, Typography,
} from '@mui/material';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import {
  api,
  type MonitorAlertPrefs,
  type MonitorDetail,
  type MonitorNotification,
  type MonitorSummary,
} from '../services/api';

const STATE_PT: Record<string, string> = {
  watching: 'Aguardando entrada', active: 'Ativa', stopped: 'Stop tocado',
  target_hit: 'Alvo tocado', expired: 'Vencida',
};
const CHANNEL_PT: Record<string, string> = {
  in_app: 'No app',
  email: 'E-mail',
  webhook: 'Webhook',
};
const STATUS_PT: Record<string, string> = {
  delivered: 'enviado',
  skipped: 'ignorado',
  failed: 'falhou',
};
const pct1 = (n: number) => `${(n * 100).toFixed(1).replace('.', ',')}%`;

export type MonitorPrefill = {
  ticker: string; direction: 'long' | 'short'; entry: number; stop: number; target: number;
  horizon_days: number; vol_annual?: number | null; size?: number;
};

const fmt = (n: number) => String(n);

const num = (v: string, fallback: number) => {
  const n = Number(String(v).replace(',', '.'));
  return Number.isFinite(n) ? n : fallback;
};

export default function MonitorPage() {
  const [items, setItems] = useState<MonitorSummary[]>([]);
  const [selected, setSelected] = useState<MonitorDetail | null>(null);
  const [notifications, setNotifications] = useState<MonitorNotification[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [smtpConfigured, setSmtpConfigured] = useState(false);
  const [prefsOpen, setPrefsOpen] = useState(false);
  const [prefs, setPrefs] = useState<MonitorAlertPrefs | null>(null);
  const [prefsSaving, setPrefsSaving] = useState(false);
  const [prefsMsg, setPrefsMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState('');
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedId = searchParams.get('id');
  const prefill = (useLocation().state as { prefill?: MonitorPrefill } | null)?.prefill;
  const [form, setForm] = useState(prefill ? {
    ticker: prefill.ticker, direction: prefill.direction, entry: fmt(prefill.entry),
    stop: fmt(prefill.stop), target: fmt(prefill.target), horizon_days: fmt(prefill.horizon_days),
    vol_pct: fmt(Math.round((prefill.vol_annual ?? 0.3) * 1000) / 10), size: fmt(prefill.size || 1),
    note: 'Vinda da operação pronta',
  } : {
    ticker: 'PETR4', direction: 'long', entry: '38', stop: '36', target: '41',
    horizon_days: '21', vol_pct: '30', size: '20', note: '',
  });
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  async function refreshList(): Promise<MonitorSummary[]> {
    const res = await api.monitorsList();
    setItems(res.monitors);
    return res.monitors;
  }

  async function refreshNotifications() {
    try {
      const res = await api.monitorNotifications();
      setNotifications(res.notifications);
      setUnreadCount(res.unread_count);
      setSmtpConfigured(res.smtp_configured);
      window.dispatchEvent(new Event('atom:monitor-notifications-changed'));
    } catch {
      // Notifications feed is additive; never block monitor list on failure.
    }
  }

  useEffect(() => {
    refreshList().catch((e: unknown) =>
      setError(e instanceof Error ? e.message : 'Falha ao listar monitores.'));
    refreshNotifications();
    api.monitorAlertPrefsGet()
      .then((p) => { setPrefs(p); setSmtpConfigured(p.smtp_configured); })
      .catch(() => { /* optional prefs */ });
  }, []);

  useEffect(() => {
    if (requestedId) {
      open(requestedId);
    }
  }, [requestedId]);

  async function open(id: string) {
    setError('');
    try {
      setSelected(await api.monitorsGet(id));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Falha ao abrir monitor.');
    }
  }

  async function declare() {
    setBusy(true);
    setError('');
    try {
      const created = await api.monitorsDeclare({
        ticker: form.ticker.trim().toUpperCase(),
        direction: form.direction as 'long' | 'short',
        entry: num(form.entry, 0), stop: num(form.stop, 0), target: num(form.target, 0),
        horizon_days: Math.round(num(form.horizon_days, 21)),
        size: num(form.size, 1), vol_annual: num(form.vol_pct, 30) / 100,
        note: form.note.trim(),
      });
      await refreshList();
      await open(created.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Falha ao declarar monitor.');
    } finally {
      setBusy(false);
    }
  }

  async function checkNow() {
    if (!selected) return;
    setChecking(true);
    setError('');
    try {
      await api.monitorsCheck(selected.id);
      await open(selected.id);
      await refreshList();
      await refreshNotifications();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Falha na verificação.');
    } finally {
      setChecking(false);
    }
  }

  async function markRead(id: string) {
    try {
      await api.monitorNotificationRead(id);
      await refreshNotifications();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Falha ao marcar alerta.');
    }
  }

  async function markAllRead() {
    try {
      await api.monitorNotificationsReadAll();
      await refreshNotifications();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Falha ao marcar alertas.');
    }
  }

  async function savePrefs() {
    if (!prefs) return;
    setPrefsSaving(true);
    setPrefsMsg('');
    setError('');
    try {
      const updated = await api.monitorAlertPrefsPut({
        email_enabled: prefs.email_enabled,
        webhook_url: prefs.webhook_url.trim(),
        notify_on_state_change: prefs.notify_on_state_change,
      });
      setPrefs({ ...prefs, ...updated });
      setPrefsMsg('Preferências de alerta salvas.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Falha ao salvar preferências.');
    } finally {
      setPrefsSaving(false);
    }
  }

  async function remove(id: string) {
    setError('');
    try {
      await api.monitorsDelete(id);
      if (selected?.id === id) setSelected(null);
      if (requestedId === id) setSearchParams({}, { replace: true });
      await refreshList();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Falha ao excluir.');
    }
  }

  return (
    <Box sx={{ maxWidth: 1100, mx: 'auto' }}>
      <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
        <Typography variant="h5" sx={{ flexGrow: 1 }}>Monitores de tese</Typography>
        <Button size="small" variant="outlined" onClick={() => setPrefsOpen((o) => !o)}>
          {prefsOpen ? 'Fechar alertas' : 'Configurar alertas'}
        </Button>
        <Button size="small" variant="outlined" onClick={() => navigate('/cliente/jornada')}>Minha jornada</Button>
      </Stack>
      <Typography color="text.secondary" sx={{ mb: 3 }}>
        Declare a operação paper (ativo, direção, entrada, stop, alvo, horizonte).
        Cada verificação lê o oráculo e avalia a tese — toques entre verificações passam despercebidos.
      </Typography>
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      <Collapse in={prefsOpen}>
        <Card variant="outlined" sx={{ mb: 3 }}>
          <CardContent>
            <Typography variant="subtitle1" fontWeight={700} gutterBottom>
              Preferências de alerta (mudança de estado)
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              Alertas no app sempre ficam registrados quando o estado muda.
              {smtpConfigured
                ? ` E-mail ativo${prefs?.account_email ? ` para ${prefs.account_email}` : ''}.`
                : ' Servidor SMTP não configurado — e-mails ficam marcados como ignorados até o administrador configurar ATOM_SMTP_*.'}
            </Typography>
            {prefsMsg && <Alert severity="success" sx={{ mb: 2 }}>{prefsMsg}</Alert>}
            {prefs && (
              <Stack spacing={1.5}>
                <FormControlLabel
                  control={
                    <Switch
                      checked={prefs.notify_on_state_change}
                      onChange={(_, v) => setPrefs({ ...prefs, notify_on_state_change: v })}
                    />
                  }
                  label="Disparar canais externos ao mudar de estado"
                />
                <FormControlLabel
                  control={
                    <Switch
                      checked={prefs.email_enabled}
                      onChange={(_, v) => setPrefs({ ...prefs, email_enabled: v })}
                    />
                  }
                  label={`Notificar por e-mail${prefs.account_email ? ` (${prefs.account_email})` : ''}`}
                />
                <TextField
                  fullWidth
                  size="small"
                  label="Webhook HTTPS (opcional)"
                  placeholder="https://hooks.exemplo.com/atom"
                  value={prefs.webhook_url}
                  onChange={(e) => setPrefs({ ...prefs, webhook_url: e.target.value })}
                />
                <Box>
                  <Button variant="contained" size="small" onClick={savePrefs} disabled={prefsSaving}>
                    {prefsSaving ? <CircularProgress size={16} /> : 'Salvar preferências'}
                  </Button>
                </Box>
              </Stack>
            )}
          </CardContent>
        </Card>
      </Collapse>

      {notifications.length > 0 && (
        <Card variant="outlined" sx={{ mb: 3, borderColor: unreadCount > 0 ? 'warning.main' : 'divider' }}>
          <CardContent>
            <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 1.5 }}>
              <Typography variant="subtitle1" fontWeight={700}>Alertas recentes</Typography>
              {unreadCount > 0 && <Chip size="small" color="warning" label={`${unreadCount} não lido(s)`} />}
              <Box sx={{ flexGrow: 1 }} />
              {unreadCount > 0 && (
                <Button size="small" onClick={markAllRead}>Marcar todos como lidos</Button>
              )}
            </Stack>
            <Stack spacing={1}>
              {notifications.slice(0, 5).map((n) => (
                <Box
                  key={n.id}
                  sx={{
                    p: 1.5,
                    border: '1px solid',
                    borderColor: n.read_at ? 'divider' : 'warning.main',
                    borderRadius: 1,
                  }}
                >
                  <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                    <Typography fontWeight={700} variant="body2">{n.title}</Typography>
                    {n.channels.map((ch) => (
                      <Chip
                        key={ch.channel}
                        size="small"
                        variant="outlined"
                        color={ch.status === 'delivered' ? 'success' : ch.status === 'failed' ? 'error' : 'default'}
                        label={`${CHANNEL_PT[ch.channel] || ch.channel}: ${STATUS_PT[ch.status] || ch.status}`}
                      />
                    ))}
                    <Box sx={{ flexGrow: 1 }} />
                    <Typography variant="caption" color="text.secondary">
                      {new Date(n.created_at).toLocaleString('pt-BR')}
                    </Typography>
                    <Button size="small" onClick={() => open(n.monitor_id)}>Ver monitor</Button>
                    {!n.read_at && (
                      <Button size="small" onClick={() => markRead(n.id)}>Marcar lida</Button>
                    )}
                  </Stack>
                  <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>{n.message}</Typography>
                </Box>
              ))}
            </Stack>
          </CardContent>
        </Card>
      )}

      <Card sx={{ mb: 3 }}>
        <CardContent>
          <Typography variant="subtitle1" fontWeight={700} gutterBottom>Declarar operação</Typography>
          <Grid container spacing={2}>
            <Grid size={{ xs: 6, md: 3 }}>
              <TextField fullWidth label="Ativo" value={form.ticker} onChange={set('ticker')} />
            </Grid>
            <Grid size={{ xs: 6, md: 3 }}>
              <ToggleButtonGroup
                exclusive fullWidth value={form.direction}
                onChange={(_, v) => v && setForm((f) => ({ ...f, direction: v }))} aria-label="Direção"
              >
                <ToggleButton value="long">Alta</ToggleButton>
                <ToggleButton value="short">Baixa</ToggleButton>
              </ToggleButtonGroup>
            </Grid>
            {[['entry', 'Entrada'], ['stop', 'Stop'], ['target', 'Alvo']].map(([k, label]) => (
              <Grid size={{ xs: 4, md: 2 }} key={k}>
                <TextField
                  fullWidth label={label} value={form[k as keyof typeof form]}
                  onChange={set(k as keyof typeof form)} inputProps={{ inputMode: 'decimal' }}
                />
              </Grid>
            ))}
            <Grid size={{ xs: 4, md: 2 }}>
              <TextField fullWidth label="Horizonte (dias)" value={form.horizon_days} onChange={set('horizon_days')} inputProps={{ inputMode: 'numeric' }} />
            </Grid>
            <Grid size={{ xs: 4, md: 2 }}>
              <TextField fullWidth label="Vol anual %" value={form.vol_pct} onChange={set('vol_pct')} inputProps={{ inputMode: 'decimal' }} />
            </Grid>
            <Grid size={{ xs: 4, md: 2 }}>
              <TextField fullWidth label="Tamanho" value={form.size} onChange={set('size')} inputProps={{ inputMode: 'decimal' }} />
            </Grid>
            <Grid size={{ xs: 12 }}>
              <TextField fullWidth label="Nota de tese (opcional)" value={form.note} onChange={set('note')} />
            </Grid>
          </Grid>
          <Button variant="contained" onClick={declare} disabled={busy} sx={{ mt: 2 }}>
            {busy ? <CircularProgress size={18} /> : 'Declarar e simular base'}
          </Button>
        </CardContent>
      </Card>

      <Grid container spacing={2}>
        <Grid size={{ xs: 12, md: 5 }}>
          <Typography variant="subtitle1" fontWeight={700} gutterBottom>
            Meus monitores ({items.length})
          </Typography>
          <Stack spacing={1}>
            {items.map((m) => (
              <Card key={m.id} variant="outlined">
                <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
                  <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                    <Typography fontWeight={700}>{m.ticker}</Typography>
                    <Chip size="small" label={m.direction === 'long' ? 'Alta' : 'Baixa'} />
                    <Chip size="small" color={m.state === 'active' ? 'success' : m.state === 'watching' ? 'default' : 'warning'} label={STATE_PT[m.state] || m.state} />
                  </Stack>
                  <Typography variant="body2" color="text.secondary">
                    {`entrada ${m.entry} · stop ${m.stop} · alvo ${m.target} · ${m.horizon_days}d`}
                    {m.last_spot != null ? ` · última ${m.last_spot}` : ''}
                  </Typography>
                  <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
                    <Button size="small" onClick={() => open(m.id)}>Abrir</Button>
                    <Button size="small" color="error" onClick={() => remove(m.id)}>Excluir</Button>
                  </Stack>
                </CardContent>
              </Card>
            ))}
            {!items.length && <Typography color="text.secondary">Nenhum monitor declarado.</Typography>}
          </Stack>
        </Grid>
        <Grid size={{ xs: 12, md: 7 }}>
          {!selected ? (
            <Typography color="text.secondary">Selecione um monitor para ver a base e o histórico.</Typography>
          ) : (
            <Card>
              <CardContent>
                <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                  <Typography variant="h6">{selected.ticker}</Typography>
                  <Chip size="small" label={STATE_PT[selected.state] || selected.state} />
                  <Box sx={{ flexGrow: 1 }} />
                  <Button
                    variant="outlined" size="small" onClick={checkNow} disabled={checking}
                  >
                    {checking ? <CircularProgress size={16} /> : 'Verificar agora'}
                  </Button>
                </Stack>
                {selected.baseline && (
                  <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
                    {`Base na declaração: P(lucro) ${pct1(selected.baseline.p_profit)} · P5 ${selected.baseline.pnl_p5} · P50 ${selected.baseline.pnl_p50} · P95 ${selected.baseline.pnl_p95}`}
                  </Typography>
                )}
                <Stack spacing={1} sx={{ mt: 2 }}>
                  {selected.checks.map((c) => (
                    <Box key={c.checked_at} sx={{ p: 1.5, border: '1px solid', borderColor: 'divider', borderRadius: 1 }}>
                      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                        <Typography variant="body2" fontWeight={700}>{c.spot}</Typography>
                        <Chip size="small" label={STATE_PT[c.state] || c.state} />
                        {!c.oracle_usable && <Chip size="small" color="warning" label="oráculo falho" />}
                        <Typography variant="caption" color="text.secondary">
                          {new Date(c.checked_at).toLocaleString('pt-BR')}
                        </Typography>
                      </Stack>
                      {c.alerts.map((a) => (
                        <Alert key={a.kind + a.text} severity={a.kind === 'state_changed' ? 'info' : 'warning'} sx={{ mt: 1 }}>
                          {a.text}
                        </Alert>
                      ))}
                    </Box>
                  ))}
                  {!selected.checks.length && (
                    <Typography color="text.secondary">Sem verificações — use “Verificar agora”.</Typography>
                  )}
                </Stack>
              </CardContent>
            </Card>
          )}
        </Grid>
      </Grid>
    </Box>
  );
}
