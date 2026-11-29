import { describe, expect, it } from 'vitest';
import {
  formatTapeChange,
  formatTapePrice,
  tapeDestination,
  tapeItemLabel,
  tapeRailLabel,
  type TapeItem,
} from './marketTape';

function item(partial: Partial<TapeItem> & Pick<TapeItem, 'symbol'>): TapeItem {
  return {
    label: partial.symbol,
    kind: 'equity',
    currency: 'BRL',
    asset_id: null,
    price: null,
    change_pct: null,
    source: null,
    as_of: null,
    status: 'indisponivel',
    ...partial,
  };
}

describe('market tape formatting', () => {
  it('formats reais, dollars and index points', () => {
    expect(formatTapePrice(42.14, 'BRL')).toBe('R$\u00a042,14');
    expect(formatTapePrice(85000.4, 'USD')).toBe('US$\u00a085.000');
    expect(formatTapePrice(150.2, 'USD')).toBe('US$\u00a0150,20');
    expect(formatTapePrice(176573, 'PTS')).toBe('176.573');
    expect(formatTapePrice(null, 'BRL')).toBe('—');
  });

  it('signs the percent change', () => {
    expect(formatTapeChange(1.5)).toBe('+1,50%');
    expect(formatTapeChange(-2.43)).toBe('-2,43%');
    expect(formatTapeChange(0)).toBe('0,00%');
    expect(formatTapeChange(null)).toBe('—');
  });

  it('names the rail from freshness', () => {
    const live = item({ symbol: 'PETR4', status: 'atual', as_of: '2026-11-29T18:00:00Z' });
    const stale = item({ symbol: 'VALE3', status: 'atrasado', as_of: '2026-11-28T12:00:00Z' });
    const missing = item({ symbol: 'ITUB4', status: 'indisponivel' });
    expect(tapeRailLabel([missing], null)).toBe('indisponível');
    expect(tapeRailLabel([live], live.as_of)).toMatch(/^atualizado/);
    expect(tapeRailLabel([stale], '2026-11-29T18:00:00Z')).toMatch(/^atrasado/);
    expect(tapeRailLabel([live, stale], live.as_of)).toMatch(/^parcial/);
  });

  it('links a name only when a page already exists', () => {
    expect(tapeDestination({ kind: 'equity', symbol: 'PETR4', asset_id: 'PETR4' }, false)).toBe('/cliente?ticker=PETR4');
    expect(tapeDestination({ kind: 'crypto', symbol: 'BTC', asset_id: 'BTC' }, true)).toBe('/cliente?ticker=BTC');
    expect(tapeDestination({ kind: 'index', symbol: 'IBOV', asset_id: null }, true)).toBe('/ibovespa');
    expect(tapeDestination({ kind: 'index', symbol: 'IBOV', asset_id: null }, false)).toBeNull();
    expect(tapeDestination({ kind: 'equity', symbol: 'ABEV3', asset_id: null }, true)).toBe('/sources?ticker=ABEV3');
    expect(tapeDestination({ kind: 'equity', symbol: 'ABEV3', asset_id: null }, false)).toBeNull();
  });

  it('builds a readable label without relying on color', () => {
    const label = tapeItemLabel(item({
      symbol: 'PETR4',
      label: 'Petrobras',
      price: 42.14,
      change_pct: -2.43,
      currency: 'BRL',
      source: 'brapi',
      status: 'atrasado',
    }));
    expect(label).toContain('Petrobras, PETR4');
    expect(label).toContain('queda de 2,43 por cento');
    expect(label).toContain('cotação atrasada');
    expect(label).toContain('brapi');
  });
});
