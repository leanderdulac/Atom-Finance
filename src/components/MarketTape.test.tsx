import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import MarketTape from './MarketTape';

const marketTape = vi.fn();
const desk = vi.hoisted(() => ({ showDesk: false }));
const auth = vi.hoisted(() => ({ token: 'session' as string | null }));

vi.mock('../services/api', () => ({
  api: { marketTape: () => marketTape() },
}));

vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({
    token: auth.token,
    user: null,
    isAuthenticated: auth.token != null,
    loading: false,
    login: async () => {},
    register: async () => {},
    logout: async () => {},
  }),
}));

vi.mock('../contexts/ClientModeContext', () => ({
  useOperatorMode: () => ({
    showDesk: desk.showDesk,
    canOperate: desk.showDesk,
    enterOperatorMode: () => {},
    exitOperatorMode: () => {},
  }),
}));

const payload = {
  as_of: '2026-11-29T18:00:00Z',
  eligible_for_live_trading: false,
  note: 'Cotações públicas para leitura.',
  items: [
    {
      symbol: 'IBOV', label: 'Ibovespa', kind: 'index', currency: 'PTS', asset_id: null,
      price: 176573, change_pct: -0.13, source: 'yfinance', as_of: '2026-11-29T18:00:00Z', status: 'atual',
    },
    {
      symbol: 'PETR4', label: 'Petrobras', kind: 'equity', currency: 'BRL', asset_id: 'PETR4',
      price: 42.14, change_pct: -2.43, source: 'brapi', as_of: '2026-11-28T12:00:00Z', status: 'atrasado',
    },
    {
      symbol: 'BTC', label: 'Bitcoin', kind: 'crypto', currency: 'USD', asset_id: 'BTC',
      price: 85000, change_pct: 1.25, source: 'binance', as_of: '2026-11-29T18:00:00Z', status: 'atual',
    },
  ],
};

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="loc">{location.pathname}{location.search}</div>;
}

function renderTape() {
  return render(
    <MemoryRouter initialEntries={['/dashboard']}>
      <MarketTape />
      <LocationProbe />
    </MemoryRouter>,
  );
}

describe('MarketTape', () => {
  beforeEach(() => {
    marketTape.mockReset();
    marketTape.mockResolvedValue(payload);
    desk.showDesk = false;
    auth.token = 'session';
    window.matchMedia = (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as unknown as MediaQueryList;
  });

  it('shows prices, signs the move, and keeps the region quiet', async () => {
    renderTape();
    const region = await screen.findByRole('region', { name: /cotações de mercado/i });
    expect(region).toHaveAttribute('aria-live', 'off');
    const petr = await screen.findByRole('link', { name: /petrobras, petr4/i });
    expect(petr).toHaveTextContent(/R\$\s*42,14/);
    expect(petr).toHaveTextContent('-2,43%');
    expect(petr).toHaveTextContent(/atrasado · brapi/i);
    expect(screen.getByRole('link', { name: /bitcoin, btc/i })).toHaveTextContent('+1,25%');
    expect(region).toHaveTextContent(/atrasado/);
  });

  it('opens the paper page for a name that already has one', async () => {
    const user = userEvent.setup();
    renderTape();
    await user.click(await screen.findByRole('link', { name: /petrobras, petr4/i }));
    expect(screen.getByTestId('loc')).toHaveTextContent('/cliente?ticker=PETR4');
  });

  it('opens the index page only when the desk is available', async () => {
    desk.showDesk = true;
    const user = userEvent.setup();
    renderTape();
    await user.click(await screen.findByRole('link', { name: /ibovespa, ibov/i }));
    expect(screen.getByTestId('loc')).toHaveTextContent('/ibovespa');
  });

  it('does not link the index in client mode', async () => {
    renderTape();
    expect((await screen.findAllByText('176.573')).length).toBeGreaterThan(0);
    expect(screen.queryByRole('link', { name: /ibovespa/i })).not.toBeInTheDocument();
  });

  it('pauses on hover and drops the duplicate when motion is reduced', async () => {
    const user = userEvent.setup();
    const { unmount } = renderTape();
    const track = await screen.findByTestId('tape-track');
    expect(document.querySelector('[data-tape-copy]')).toBeTruthy();
    await user.hover(screen.getByRole('region', { name: /cotações de mercado/i }));
    expect(track).toHaveStyle({ animationPlayState: 'paused' });
    unmount();

    window.matchMedia = (query: string) => ({
      matches: query.includes('prefers-reduced-motion'),
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as unknown as MediaQueryList;
    renderTape();
    expect((await screen.findAllByText('176.573')).length).toBeGreaterThan(0);
    expect(document.querySelector('[data-tape-copy]')).toBeNull();
    expect(document.querySelector('.atom-tape-static')).toBeTruthy();
  });

  it('stays on screen when the quote request fails', async () => {
    marketTape.mockRejectedValue(new Error('sem rede'));
    renderTape();
    expect(await screen.findByText(/cotações indisponíveis no momento/i)).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /cotações de mercado/i })).toBeInTheDocument();
  });

  it('loads the strip when a session appears', async () => {
    auth.token = null;
    marketTape.mockRejectedValueOnce(new Error('sem sessão'));
    const view = renderTape();
    expect(await screen.findByText(/cotações indisponíveis no momento/i)).toBeInTheDocument();
    auth.token = 'session';
    marketTape.mockResolvedValue(payload);
    view.rerender(
      <MemoryRouter initialEntries={['/dashboard']}>
        <MarketTape />
        <LocationProbe />
      </MemoryRouter>,
    );
    expect(await screen.findByRole('link', { name: /petrobras, petr4/i })).toBeInTheDocument();
  });
});
