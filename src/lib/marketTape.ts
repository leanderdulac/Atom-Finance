/** Formatting and navigation for the quote strip. No advice, no orders. */

export interface TapeItem {
  symbol: string;
  label: string;
  kind: 'index' | 'equity' | 'crypto' | string;
  currency: 'BRL' | 'USD' | 'PTS' | string;
  asset_id: string | null;
  price: number | null;
  change_pct: number | null;
  source: string | null;
  as_of: string | null;
  status: 'atual' | 'atrasado' | 'indisponivel' | string;
}

export function formatTapePrice(price: number | null, currency: string): string {
  if (price == null || !Number.isFinite(price)) return '—';
  const digits = currency === 'PTS' || Math.abs(price) >= 1000 ? 0 : 2;
  const neg = price < 0;
  const [whole, frac = ''] = Math.abs(price).toFixed(digits).split('.');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  const body = `${neg ? '-' : ''}${grouped}${digits > 0 ? `,${frac}` : ''}`;
  if (currency === 'BRL') return `R$\u00a0${body}`;
  if (currency === 'USD') return `US$\u00a0${body}`;
  return body;
}

export function formatTapeChange(pct: number | null): string {
  if (pct == null || !Number.isFinite(pct)) return '—';
  const digits = Math.abs(pct).toFixed(2).replace('.', ',');
  if (pct > 0) return `+${digits}%`;
  if (pct < 0) return `-${digits}%`;
  return `${digits}%`;
}

export function formatTapeWhen(iso: string | null): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
}

export function tapeRailLabel(items: TapeItem[], fetchedAt: string | null): string {
  if (!items.length || items.every((item) => item.status === 'indisponivel')) return 'indisponível';
  const stale = items.some((item) => item.status === 'atrasado');
  const live = items.some((item) => item.status === 'atual');
  if (stale && !live) {
    const oldest = items
      .filter((item) => item.status === 'atrasado' && item.as_of)
      .map((item) => item.as_of as string)
      .sort()[0];
    const when = formatTapeWhen(oldest || fetchedAt);
    return when ? `atrasado · ${when}` : 'atrasado';
  }
  const when = formatTapeWhen(fetchedAt);
  if (stale && live) return when ? `parcial · ${when}` : 'parcial';
  return when ? `atualizado · ${when}` : 'atualizado';
}

/** Where a click goes, if this symbol already has a page. */
export function tapeDestination(item: Pick<TapeItem, 'kind' | 'symbol' | 'asset_id'>, showDesk: boolean): string | null {
  if (item.asset_id) return `/cliente?ticker=${encodeURIComponent(item.asset_id)}`;
  if (item.kind === 'index') return showDesk ? '/ibovespa' : null;
  if (showDesk && item.kind === 'equity' && /^[A-Z]{4}\d{1,2}$/.test(item.symbol)) {
    return `/sources?ticker=${encodeURIComponent(item.symbol)}`;
  }
  return null;
}

const SOURCE_LABEL: Record<string, string> = {
  brapi: 'brapi',
  binance: 'Binance',
  yfinance: 'Yahoo',
};

export function tapeSourceLabel(source: string | null): string {
  if (!source) return '';
  return SOURCE_LABEL[source] || source;
}

export function tapeItemLabel(item: TapeItem): string {
  const name = item.label && item.label !== item.symbol ? `${item.label}, ${item.symbol}` : item.symbol;
  const price = formatTapePrice(item.price, item.currency);
  let change = 'variação indisponível';
  if (item.change_pct != null && Number.isFinite(item.change_pct)) {
    const magnitude = Math.abs(item.change_pct).toFixed(2).replace('.', ',');
    change = item.change_pct > 0
      ? `alta de ${magnitude} por cento`
      : item.change_pct < 0
        ? `queda de ${magnitude} por cento`
        : 'variação zero';
  }
  const freshness = item.status === 'atrasado'
    ? ', cotação atrasada'
    : item.status === 'indisponivel'
      ? ', cotação indisponível'
      : '';
  const source = tapeSourceLabel(item.source);
  const via = source ? `, fonte ${source}` : '';
  return `${name}, ${price}, ${change}${freshness}${via}`;
}
