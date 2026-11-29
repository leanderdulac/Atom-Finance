import { describe, expect, it } from 'vitest';
import { splitResearchToday, type ResearchTodayItem } from './researchToday';

function row(partial: Partial<ResearchTodayItem> & Pick<ResearchTodayItem, 'id' | 'created_at'>): ResearchTodayItem {
  return {
    status: 'completed',
    hypothesis: 'momentum líquido',
    model: 'ridge',
    data_source: 'yahoo',
    assessment: 'insufficient_evidence',
    ...partial,
  };
}

describe('splitResearchToday', () => {
  const now = new Date(2026, 10, 29, 18, 0, 0);

  it('keeps only rows from the local calendar day and still reports the latest', () => {
    const today = new Date(2026, 10, 29, 9, 30, 0).toISOString();
    const yesterday = new Date(2026, 10, 28, 22, 0, 0).toISOString();
    const split = splitResearchToday([
      row({ id: 'old', created_at: yesterday, hypothesis: 'ontem' }),
      row({ id: 'new', created_at: today, hypothesis: 'hoje' }),
      row({ id: 'bad', created_at: 'não é data' }),
    ], now);
    expect(split.todays.map((item) => item.id)).toEqual(['new']);
    expect(split.latest?.id).toBe('new');
  });

  it('returns an empty day when the journal is older', () => {
    const yesterday = new Date(2026, 10, 28, 11, 0, 0).toISOString();
    const split = splitResearchToday([row({ id: 'old', created_at: yesterday })], now);
    expect(split.todays).toEqual([]);
    expect(split.latest?.id).toBe('old');
  });
});
