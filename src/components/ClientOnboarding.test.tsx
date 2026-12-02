import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import ClientOnboarding, { ONBOARDING_STORAGE_KEY } from './ClientOnboarding';

describe('ClientOnboarding', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('walks through the 3 steps on first access and persists dismissal', async () => {
    const user = userEvent.setup();
    render(<ClientOnboarding />);

    expect(screen.getByText(/passo 1 de 3/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /próximo/i }));
    expect(screen.getByText(/passo 2 de 3/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /anterior/i }));
    expect(screen.getByText(/passo 1 de 3/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /próximo/i }));
    await user.click(screen.getByRole('button', { name: /próximo/i }));
    expect(screen.getByText(/passo 3 de 3/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /entendi, começar/i }));
    expect(localStorage.getItem(ONBOARDING_STORAGE_KEY)).toBe('done');
    expect(screen.queryByText(/passo 3 de 3/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /guia inicial/i }));
    expect(screen.getByText(/passo 1 de 3/i)).toBeInTheDocument();
  });

  it('starts collapsed if already completed and allows skipping', async () => {
    localStorage.setItem(ONBOARDING_STORAGE_KEY, 'done');
    const user = userEvent.setup();
    render(<ClientOnboarding />);
    expect(screen.queryByText(/passo 1 de 3/i)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /guia inicial/i }));
    expect(screen.getByText(/passo 1 de 3/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /pular guia/i }));
    expect(screen.queryByText(/passo 1 de 3/i)).not.toBeInTheDocument();
  });
});
