import { describe, expect, it } from 'vitest';
import { buildResearchQuality, type ResearchQualityInput } from './researchQuality';

function base(partial: Partial<ResearchQualityInput> = {}): ResearchQualityInput {
  return {
    sharpeNet: 0.8,
    netReturnPct: 1.2,
    commissionBps: 5,
    slippageBps: 5,
    costPaidPct: 0.4,
    priceBasis: 'adjusted',
    dataSource: 'yahoo:PETR4.SA',
    cutoff: '2026-11-27',
    model: 'ridge',
    futureTraining: false,
    executionDelayBars: 1,
    assessment: 'insufficient_evidence',
    ...partial,
  };
}

describe('research quality decomposition', () => {
  it('keeps DSR absent and records the metadata the protocol actually has', () => {
    const view = buildResearchQuality(base());
    const dsr = view.components.find((row) => row.id === 'dsr');
    expect(dsr?.tone).toBe('ausente');
    expect(dsr?.detail).toMatch(/não registra N/i);
    expect(view.components.find((row) => row.id === 'sharpe')?.tone).toBe('ok');
    expect(view.components.find((row) => row.id === 'custos')?.tone).toBe('ok');
    expect(view.components.find((row) => row.id === 'causal')?.tone).toBe('ok');
    expect(view.metadata).toEqual([
      { label: 'Fonte', value: 'yahoo:PETR4.SA' },
      { label: 'Data de corte', value: '27/11/2026' },
      { label: 'Família', value: 'Ridge' },
      { label: 'N de tentativas', value: 'Não registrado' },
      { label: 'Premissa de custos', value: '5 bps de comissão + 5 bps de slippage, por lado' },
    ]);
    expect(view.assessmentLabel).toMatch(/evidência insuficiente/i);
  });

  it('flags a weak sharpe, zero costs and an unconfirmed causal clock', () => {
    const view = buildResearchQuality(base({
      sharpeNet: 0.2,
      netReturnPct: -1,
      commissionBps: 0,
      slippageBps: 0,
      priceBasis: 'unverified',
      futureTraining: true,
      executionDelayBars: 0,
      assessment: 'candidate_for_independent_review',
    }));
    expect(view.components.find((row) => row.id === 'sharpe')?.tone).toBe('atencao');
    expect(view.components.find((row) => row.id === 'custos')?.tone).toBe('atencao');
    expect(view.components.find((row) => row.id === 'causal')?.tone).toBe('atencao');
    expect(view.assessmentLabel).toMatch(/revisão independente/i);
  });

  it('does not invent a sharpe when the run has no result yet', () => {
    const view = buildResearchQuality(base({
      sharpeNet: null,
      netReturnPct: null,
      costPaidPct: null,
      futureTraining: null,
      executionDelayBars: null,
      priceBasis: null,
      assessment: null,
    }));
    expect(view.components.find((row) => row.id === 'sharpe')?.tone).toBe('ausente');
    expect(view.components.find((row) => row.id === 'causal')?.tone).toBe('ausente');
    expect(view.assessmentLabel).toBeNull();
  });
});
