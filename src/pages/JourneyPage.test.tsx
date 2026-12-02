import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import JourneyPage from './JourneyPage';

const clientPaperOperations = vi.fn();
const monitorsList = vi.fn();

vi.mock('../services/api', () => ({
  api: {
    clientPaperOperations: (...a: unknown[]) => clientPaperOperations(...a),
    monitorsList: (...a: unknown[]) => monitorsList(...a),
  },
}));

const TRADE = {
  id: 't1', status: 'watching', created_at: '2026-11-20T10:00:00+00:00', ticker: 'PETR4',
  strategy: 'long_stock', direction: 'long_bias', entry: { trigger: 38.2 }, exit: { invalidation: 36, target: 41 },
  last: { kind: 'mark', net_pnl_brl: -12.5, alerts: ['Cotação antiga'] },
};
const MONITOR = {
  id: 'm1', ticker: 'ETHUSDT', direction: 'short', entry: 3500, stop: 3650, target: 3200,
  horizon_days: 7, state: 'active', declared_at: '2026-11-25T10:00:00+00:00',
  last_spot: 3480, last_check: null,
};

function renderPage() {
  return render(<MemoryRouter><JourneyPage /></MemoryRouter>);
}

describe('JourneyPage', () => {
  beforeEach(() => { clientPaperOperations.mockReset(); monitorsList.mockReset(); });

  it('merges paper trades and monitors newest first with state and alerts', async () => {
    clientPaperOperations.mockResolvedValue({ trades: [TRADE], aggregate: { reserved_risk_brl: 100 } });
    monitorsList.mockResolvedValue({ monitors: [MONITOR] });
    renderPage();
    expect(await screen.findByText('ETHUSDT')).toBeInTheDocument();
    const tickers = screen.getAllByText(/^(PETR4|ETHUSDT)$/).map((n) => n.textContent);
    expect(tickers).toEqual(['ETHUSDT', 'PETR4']);
    expect(screen.getByText('Aguardando gatilho')).toBeInTheDocument();
    expect(screen.getByText('Ativa')).toBeInTheDocument();
    expect(screen.getByText('Cotação antiga')).toBeInTheDocument();
    expect(screen.getByText(/resultado marcado/i)).toBeInTheDocument();
  });

  it('still shows monitors when the paper diary fails', async () => {
    clientPaperOperations.mockRejectedValue(new Error('boom'));
    monitorsList.mockResolvedValue({ monitors: [MONITOR] });
    renderPage();
    expect(await screen.findByText('ETHUSDT')).toBeInTheDocument();
    expect(screen.getByText(/diário paper/i, { selector: '.MuiAlert-message' })).toBeInTheDocument();
  });

  it('guides the first operation when nothing exists', async () => {
    clientPaperOperations.mockResolvedValue({ trades: [], aggregate: { reserved_risk_brl: 0 } });
    monitorsList.mockResolvedValue({ monitors: [] });
    renderPage();
    expect(await screen.findByText(/sua jornada começa/i)).toBeInTheDocument();
  });

  it('deep-links from a monitor card to /cliente/monitores?id=...', async () => {
    clientPaperOperations.mockResolvedValue({ trades: [], aggregate: { reserved_risk_brl: 0 } });
    monitorsList.mockResolvedValue({ monitors: [MONITOR] });
    function Echo() {
      const loc = useLocation();
      return <div>{`${loc.pathname}${loc.search}`}</div>;
    }
    render(
      <MemoryRouter initialEntries={['/cliente/jornada']}>
        <Routes>
          <Route path="/cliente/jornada" element={<JourneyPage />} />
          <Route path="/cliente/monitores" element={<Echo />} />
        </Routes>
      </MemoryRouter>,
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Abrir monitor' }));
    expect(await screen.findByText('/cliente/monitores?id=m1')).toBeInTheDocument();
  });
});
