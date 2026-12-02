import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import ResearchQualityPanel from './ResearchQualityPanel';

describe('ResearchQualityPanel', () => {
  it('shows the four gate pieces and the report metadata', () => {
    render(
      <ResearchQualityPanel
        input={{
          sharpeNet: 0.2,
          netReturnPct: -0.4,
          commissionBps: 5,
          slippageBps: 5,
          costPaidPct: 0.3,
          priceBasis: 'adjusted',
          dataSource: 'yahoo:PETR4.SA',
          cutoff: '2026-11-27',
          model: 'ridge',
          futureTraining: false,
          executionDelayBars: 1,
          assessment: 'insufficient_evidence',
        }}
      />,
    );
    expect(screen.getByText('Sharpe líquido')).toBeInTheDocument();
    expect(screen.getByText('Sharpe deflacionado')).toBeInTheDocument();
    expect(screen.getByText('Custos')).toBeInTheDocument();
    expect(screen.getByText('Checagens causais')).toBeInTheDocument();
    expect(screen.getByText(/não foi deflacionado/i)).toBeInTheDocument();
    expect(screen.getByText('27/11/2026')).toBeInTheDocument();
    expect(screen.getByText(/recomendação de compra ou venda/i)).toBeInTheDocument();
    expect(screen.getByText(/evidência insuficiente/i)).toBeInTheDocument();
  });
});
