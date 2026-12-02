import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import MonitorPage from './MonitorPage';

const monitorsList = vi.fn();
const monitorsDeclare = vi.fn();
const monitorsGet = vi.fn();
const monitorsCheck = vi.fn();
const monitorsDelete = vi.fn();
const monitorNotifications = vi.fn();
const monitorNotificationRead = vi.fn();
const monitorNotificationsReadAll = vi.fn();
const monitorAlertPrefsGet = vi.fn();
const monitorAlertPrefsPut = vi.fn();

vi.mock('../services/api', () => ({
  api: {
    monitorsList: (...a: unknown[]) => monitorsList(...a),
    monitorsDeclare: (...a: unknown[]) => monitorsDeclare(...a),
    monitorsGet: (...a: unknown[]) => monitorsGet(...a),
    monitorsCheck: (...a: unknown[]) => monitorsCheck(...a),
    monitorsDelete: (...a: unknown[]) => monitorsDelete(...a),
    monitorNotifications: (...a: unknown[]) => monitorNotifications(...a),
    monitorNotificationRead: (...a: unknown[]) => monitorNotificationRead(...a),
    monitorNotificationsReadAll: (...a: unknown[]) => monitorNotificationsReadAll(...a),
    monitorAlertPrefsGet: (...a: unknown[]) => monitorAlertPrefsGet(...a),
    monitorAlertPrefsPut: (...a: unknown[]) => monitorAlertPrefsPut(...a),
  },
}));

const ROW = {
  id: 'm1', ticker: 'PETR4', direction: 'long', entry: 38, stop: 36, target: 41,
  horizon_days: 21, state: 'watching', declared_at: '2026-01-05T12:00:00+00:00',
  last_spot: null, last_check: null,
};

const DETAIL = {
  ...ROW, size: 20, vol_annual: 0.3, entered_at: null, entry_px: null, note: '',
  baseline: { p_profit: 0.42, pnl_p5: -50, pnl_p50: 5, pnl_p95: 90 },
  checks: [],
};

describe('MonitorPage', () => {
  beforeEach(() => {
    monitorsList.mockReset().mockResolvedValue({ monitors: [] });
    monitorsDeclare.mockReset();
    monitorsGet.mockReset().mockResolvedValue(DETAIL);
    monitorsCheck.mockReset();
    monitorsDelete.mockReset().mockResolvedValue({ deleted: 'm1' });
    monitorNotifications.mockReset().mockResolvedValue({
      notifications: [], unread_count: 0, smtp_configured: false,
    });
    monitorNotificationRead.mockReset().mockResolvedValue({ ok: true });
    monitorNotificationsReadAll.mockReset().mockResolvedValue({ ok: true });
    monitorAlertPrefsGet.mockReset().mockResolvedValue({
      email_enabled: true, webhook_url: '', notify_on_state_change: true,
      smtp_configured: false, account_email: 'alice@acme.test',
    });
    monitorAlertPrefsPut.mockReset().mockResolvedValue({
      email_enabled: true, webhook_url: 'https://hooks.acme.test/atom',
      notify_on_state_change: true, smtp_configured: false,
    });
  });

  function renderPage() {
    return render(<MemoryRouter><MonitorPage /></MemoryRouter>);
  }

  it('lists monitors and opens the detail with baseline', async () => {
    monitorsList.mockResolvedValue({ monitors: [ROW] });
    renderPage();
    expect(await screen.findByText('PETR4')).toBeInTheDocument();
    expect(screen.getByText('Aguardando entrada')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Abrir' }));
    expect(await screen.findByText(/P\(lucro\) 42,0%/)).toBeInTheDocument();
  });

  it('declares with mapped numbers and refreshes', async () => {
    monitorsDeclare.mockResolvedValue({ id: 'm2', state: 'watching', baseline: {} });
    monitorsList.mockResolvedValue({ monitors: [] });
    renderPage();
    await userEvent.click(screen.getByRole('button', { name: /declarar e simular base/i }));
    expect(monitorsDeclare).toHaveBeenCalledWith(expect.objectContaining({
      ticker: 'PETR4', direction: 'long', entry: 38, stop: 36, target: 41,
      horizon_days: 21, vol_annual: 0.3, size: 20,
    }));
    expect(await screen.findByText('Meus monitores (0)')).toBeInTheDocument();
  });

  it('prefills the declaration from a ready operation', async () => {
    monitorsList.mockResolvedValue({ monitors: [] });
    monitorsDeclare.mockResolvedValue({ id: 'm3', state: 'watching', baseline: {} });
    const prefill = {
      ticker: 'ETHUSDT', direction: 'short', entry: 3500, stop: 3650, target: 3200,
      horizon_days: 7, vol_annual: 0.65, size: 0.5,
    };
    render(
      <MemoryRouter initialEntries={[{ pathname: '/cliente/monitores', state: { prefill } }]}>
        <MonitorPage />
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole('button', { name: /declarar e simular base/i }));
    expect(monitorsDeclare).toHaveBeenCalledWith(expect.objectContaining({
      ticker: 'ETHUSDT', direction: 'short', entry: 3500, stop: 3650, target: 3200,
      horizon_days: 7, vol_annual: 0.65, size: 0.5,
    }));
  });

  it('checks the monitor and shows fresh alerts', async () => {
    monitorsList.mockResolvedValue({ monitors: [{ ...ROW, state: 'active' }] });
    monitorsGet.mockResolvedValue({
      ...DETAIL, state: 'active',
      checks: [{
        checked_at: '2026-01-06T12:00:00+00:00', spot: 36.2, oracle_usable: true,
        state: 'active', alerts: [{ kind: 'near_stop', text: 'Stop a 10% da distância inicial.' }],
        metrics: {},
      }],
    });
    monitorsCheck.mockResolvedValue({ id: 'm1', state: 'active' });
    renderPage();
    await userEvent.click(await screen.findByRole('button', { name: 'Abrir' }));
    await userEvent.click(screen.getByRole('button', { name: /verificar agora/i }));
    expect(monitorsCheck).toHaveBeenCalledWith('m1');
    expect(await screen.findByText(/Stop a 10%/)).toBeInTheDocument();
  });

  it('surfaces backend errors and deletes', async () => {
    monitorsDeclare.mockRejectedValueOnce(new Error('stop < entry < target'));
    renderPage();
    await userEvent.click(screen.getByRole('button', { name: /declarar e simular base/i }));
    expect(await screen.findByText(/stop < entry < target/)).toBeInTheDocument();
    monitorsList.mockResolvedValue({ monitors: [ROW] });
    renderPage();
    await userEvent.click(await screen.findByRole('button', { name: 'Excluir' }));
    expect(monitorsDelete).toHaveBeenCalledWith('m1');
  });

  it('displays state-transition alerts, marks read, and saves alert preferences', async () => {
    monitorNotifications.mockResolvedValue({
      notifications: [{
        id: 'n1', monitor_id: 'm1', ticker: 'PETR4', prev_state: 'watching', new_state: 'active',
        kind: 'state_changed', title: 'PETR4: Ativa',
        message: "Monitor de PETR4 mudou de 'Aguardando entrada' para 'Ativa' no preço 38.05.",
        spot: 38.05,
        channels: [
          { channel: 'in_app', status: 'delivered' },
          { channel: 'email', status: 'skipped', reason: 'smtp_not_configured' },
        ],
        created_at: '2026-12-01T10:00:00+00:00', read_at: null,
      }],
      unread_count: 1,
      smtp_configured: false,
    });
    renderPage();
    expect(await screen.findByText('PETR4: Ativa')).toBeInTheDocument();
    expect(screen.getByText('1 não lido(s)')).toBeInTheDocument();
    expect(screen.getByText('E-mail: ignorado')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Marcar lida' }));
    expect(monitorNotificationRead).toHaveBeenCalledWith('n1');

    await userEvent.click(screen.getByRole('button', { name: /configurar alertas/i }));
    const webhookInput = await screen.findByLabelText(/webhook https/i);
    await userEvent.type(webhookInput, 'https://hooks.acme.test/atom');
    await userEvent.click(screen.getByRole('button', { name: /salvar preferências/i }));
    expect(monitorAlertPrefsPut).toHaveBeenCalledWith({
      email_enabled: true,
      webhook_url: 'https://hooks.acme.test/atom',
      notify_on_state_change: true,
    });
    expect(await screen.findByText(/preferências de alerta salvas/i)).toBeInTheDocument();
  });

  it('opens a specific monitor when ?id= is present in the URL', async () => {
    monitorsList.mockResolvedValue({ monitors: [ROW] });
    render(
      <MemoryRouter initialEntries={['/cliente/monitores?id=m1']}>
        <MonitorPage />
      </MemoryRouter>,
    );
    expect(monitorsGet).toHaveBeenCalledWith('m1');
    expect(await screen.findByText(/P\(lucro\) 42,0%/)).toBeInTheDocument();
  });
});
