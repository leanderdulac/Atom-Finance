import { useEffect, useState } from 'react';
import { Box, Typography } from '@mui/material';
import { Link } from 'react-router-dom';
import { api, type MarketTape as MarketTapePayload } from '../services/api';
import { useAuth } from '../contexts/AuthContext';
import { useOperatorMode } from '../contexts/ClientModeContext';
import {
  formatTapeChange,
  formatTapePrice,
  tapeDestination,
  tapeItemLabel,
  tapeRailLabel,
  tapeSourceLabel,
  type TapeItem,
} from '../lib/marketTape';

export const TAPE_HEIGHT = 36;
const REFRESH_MS = 60_000;

function directionColor(pct: number | null): string {
  if (pct == null || !Number.isFinite(pct) || pct === 0) return 'var(--atom-text-muted)';
  return pct > 0 ? '#1f9d55' : '#e23d3d';
}

function TapeCells({ items, interactive, showDesk }: { items: TapeItem[]; interactive: boolean; showDesk: boolean }) {
  return (
    <>
      {items.map((item) => {
        const dest = interactive ? tapeDestination(item, showDesk) : null;
        const label = tapeItemLabel(item);
        const source = tapeSourceLabel(item.source);
        const title = [label, item.as_of ? `às ${item.as_of}` : ''].filter(Boolean).join(' ');
        const body = (
          <>
            <Box component="span" sx={{ fontWeight: 700 }}>{item.symbol}</Box>
            <Box component="span">{formatTapePrice(item.price, item.currency)}</Box>
            <Box component="span" sx={{ color: directionColor(item.change_pct), fontWeight: 650 }}>
              {formatTapeChange(item.change_pct)}
            </Box>
            {item.status === 'atrasado' && (
              <Box component="span" sx={{ color: 'var(--atom-text-faint)' }}>atrasado{source ? ` · ${source}` : ''}</Box>
            )}
          </>
        );
        const sx = {
          display: 'inline-flex',
          alignItems: 'center',
          gap: 0.75,
          px: 1.5,
          borderRight: '1px solid',
          borderColor: 'divider',
          color: 'text.primary',
          textDecoration: 'none',
          whiteSpace: 'nowrap' as const,
          fontVariantNumeric: 'tabular-nums',
          '&:hover': dest ? { bgcolor: 'action.hover' } : undefined,
        };
        if (dest) {
          return (
            <Box key={item.symbol} component={Link} to={dest} aria-label={label} title={title} sx={sx}>
              {body}
            </Box>
          );
        }
        return (
          <Box key={item.symbol} component="span" aria-label={interactive ? label : undefined} title={title} sx={sx}>
            {body}
          </Box>
        );
      })}
    </>
  );
}

export default function MarketTape() {
  const { showDesk } = useOperatorMode();
  const { token } = useAuth();
  const [tape, setTape] = useState<MarketTapePayload | null>(null);
  const [failed, setFailed] = useState(false);
  const [paused, setPaused] = useState(false);
  const [reduceMotion, setReduceMotion] = useState(false);

  useEffect(() => {
    const media = window.matchMedia('(prefers-reduced-motion: reduce)');
    const apply = () => setReduceMotion(media.matches);
    apply();
    media.addEventListener?.('change', apply);
    return () => media.removeEventListener?.('change', apply);
  }, []);

  useEffect(() => {
    let cancelled = false;
    const load = () => {
      api.marketTape()
        .then((data) => {
          if (cancelled) return;
          setTape(data);
          setFailed(false);
        })
        .catch(() => {
          if (cancelled) return;
          setFailed(true);
        });
    };
    load();
    const timer = window.setInterval(load, REFRESH_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [token]);

  const items = (tape?.items ?? []) as TapeItem[];
  const rail = items.length
    ? tapeRailLabel(items, tape?.as_of ?? null)
    : failed
      ? 'indisponível'
      : 'carregando';
  const staticTrack = reduceMotion;

  return (
    <Box
      className={staticTrack ? 'atom-tape atom-tape-static' : 'atom-tape'}
      role="region"
      aria-label="Cotações de mercado"
      aria-live="off"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocusCapture={() => setPaused(true)}
      onBlurCapture={() => setPaused(false)}
      sx={{
        position: 'fixed',
        top: 0,
        left: 0,
        right: 0,
        zIndex: (theme) => theme.zIndex.drawer + 2,
        height: TAPE_HEIGHT,
        boxSizing: 'border-box',
        display: 'flex',
        alignItems: 'stretch',
        bgcolor: 'background.paper',
        borderBottom: '1px solid',
        borderColor: 'divider',
        fontFamily: 'var(--atom-font-mono)',
        fontSize: { xs: '0.72rem', sm: '0.78rem' },
      }}
    >
      <Typography
        component="span"
        sx={{
          display: 'flex',
          alignItems: 'center',
          px: 1.25,
          flexShrink: 0,
          fontFamily: 'var(--atom-font-sans)',
          fontSize: '0.68rem',
          fontWeight: 700,
          letterSpacing: '0.06em',
          textTransform: 'uppercase',
          color: 'text.secondary',
          borderRight: '1px solid',
          borderColor: 'divider',
        }}
      >
        Leitura
      </Typography>
      <Box
        sx={{
          flex: 1,
          minWidth: 0,
          overflow: staticTrack ? 'auto' : 'hidden',
          display: 'flex',
          alignItems: 'center',
        }}
      >
        {items.length === 0 ? (
          <Typography component="span" sx={{ px: 1.5, color: 'text.secondary', fontFamily: 'var(--atom-font-sans)', fontSize: '0.75rem' }}>
            {failed ? 'Cotações indisponíveis no momento.' : 'Carregando cotações…'}
          </Typography>
        ) : (
          <Box
            className="atom-tape-track"
            data-testid="tape-track"
            sx={{ display: 'flex', width: 'max-content', alignItems: 'center', height: '100%' }}
            style={{ animationPlayState: paused || staticTrack ? 'paused' : 'running' }}
          >
            <TapeCells items={items} interactive showDesk={showDesk} />
            {!staticTrack && (
              <Box component="span" aria-hidden data-tape-copy="true" sx={{ display: 'inline-flex', height: '100%' }}>
                <TapeCells items={items} interactive={false} showDesk={showDesk} />
              </Box>
            )}
          </Box>
        )}
      </Box>
      <Typography
        component="span"
        sx={{
          display: 'flex',
          alignItems: 'center',
          px: 1.25,
          flexShrink: 0,
          maxWidth: { xs: 108, sm: 220 },
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
          fontFamily: 'var(--atom-font-sans)',
          fontSize: '0.68rem',
          color: rail.startsWith('atrasado') || rail.startsWith('parcial') ? 'warning.main' : 'text.secondary',
          borderLeft: '1px solid',
          borderColor: 'divider',
        }}
      >
        {rail}
      </Typography>
      {tape?.note && (
        <Box
          component="span"
          sx={{
            position: 'absolute',
            width: 1,
            height: 1,
            padding: 0,
            margin: -1,
            overflow: 'hidden',
            clip: 'rect(0 0 0 0)',
            whiteSpace: 'nowrap',
            border: 0,
          }}
        >
          {tape.note}
        </Box>
      )}
    </Box>
  );
}
