import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import ResearchToday from './ResearchToday';

const now = new Date(2026, 10, 29, 18, 0, 0);

describe('ResearchToday', () => {
  it('lists today and opens the record', async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    render(
      <ResearchToday
        now={now}
        onOpen={onOpen}
        items={[{
          id: 'exp-1',
          created_at: new Date(2026, 10, 29, 10, 0, 0).toISOString(),
          status: 'completed',
          hypothesis: 'momentum de 20 dias depois dos custos',
          model: 'ridge',
          data_source: 'yahoo',
          assessment: 'insufficient_evidence',
        }]}
      />,
    );
    expect(screen.getByRole('heading', { name: /o que mudou no diário/i })).toBeInTheDocument();
    expect(screen.getByText(/1 tentativa hoje/i)).toBeInTheDocument();
    expect(screen.getByText(/não indica compra ou venda/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /abrir registro/i }));
    expect(onOpen).toHaveBeenCalledWith('exp-1');
  });

  it('says when the journal did not move today', () => {
    render(
      <ResearchToday
        now={now}
        onOpen={() => {}}
        items={[{
          id: 'exp-old',
          created_at: new Date(2026, 10, 28, 15, 0, 0).toISOString(),
          status: 'completed',
          hypothesis: 'pares com embargo',
          model: 'ridge',
          data_source: 'yahoo',
          assessment: null,
        }]}
      />,
    );
    expect(screen.getByText(/nenhuma tentativa nova hoje/i)).toBeInTheDocument();
    expect(screen.getByText(/pares com embargo/i)).toBeInTheDocument();
  });
});
