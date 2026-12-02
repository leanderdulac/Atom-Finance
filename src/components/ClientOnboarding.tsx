import { useState } from 'react';
import {
  Box, Button, Card, CardContent, Chip, Stack, Typography,
} from '@mui/material';

export const ONBOARDING_STORAGE_KEY = 'atom.clientOnboarding.v1';

const STEPS = [
  {
    badge: 'Passo 1 de 3 · Paper, não corretora',
    title: 'Tudo aqui é simulação controlada',
    body: 'Você escolhe o ativo, o prazo, o perfil e o tipo de estrutura. Nenhuma ordem é enviada para corretora nenhuma — você testa hipóteses com níveis explícitos de entrada, stop e alvo.',
  },
  {
    badge: 'Passo 2 de 3 · Simulação e «O que quebrou»',
    title: 'Números com premissas visíveis',
    body: 'Cada simulação mostra P(lucro), percentis e risco máximo junto do bloco «O que quebrou», que explica onde o modelo simplifica a realidade. Quando falta dado confiável, o sistema recusa montar em vez de inventar.',
  },
  {
    badge: 'Passo 3 de 3 · Monitor e jornada',
    title: 'Acompanhe sem adivinhar',
    body: 'Depois de montar, você pode salvar no diário paper ou clicar em «Acompanhar com monitor». Mudanças de estado (entrada tocada, stop, alvo ou vencimento) geram alertas aqui e nos canais que você configurar.',
  },
];

function isDone(): boolean {
  try {
    return localStorage.getItem(ONBOARDING_STORAGE_KEY) === 'done';
  } catch {
    return false;
  }
}

function markDone(): void {
  try {
    localStorage.setItem(ONBOARDING_STORAGE_KEY, 'done');
  } catch {
    // Private mode / restricted storage: keep dismissed in component state only.
  }
}

export default function ClientOnboarding() {
  const [open, setOpen] = useState<boolean>(() => !isDone());
  const [step, setStep] = useState(0);

  function finish() {
    markDone();
    setOpen(false);
    setStep(0);
  }

  if (!open) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'flex-end' }}>
        <Button size="small" variant="text" onClick={() => { setStep(0); setOpen(true); }}>
          Guia inicial (3 passos)
        </Button>
      </Box>
    );
  }

  const current = STEPS[step];
  const isLast = step === STEPS.length - 1;

  return (
    <Card
      variant="outlined"
      aria-label="Guia de primeiro acesso"
      sx={{
        borderColor: 'primary.main',
        bgcolor: 'background.paper',
      }}
    >
      <CardContent>
        <Stack direction="row" spacing={1} alignItems="center" justifyContent="space-between" flexWrap="wrap" useFlexGap>
          <Chip size="small" color="primary" label={current.badge} />
          <Stack direction="row" spacing={0.75}>
            {STEPS.map((s, idx) => (
              <Box
                key={s.badge}
                sx={{
                  width: 24,
                  height: 6,
                  borderRadius: 99,
                  bgcolor: idx === step ? 'primary.main' : 'action.disabledBackground',
                }}
              />
            ))}
          </Stack>
        </Stack>

        <Typography variant="h6" sx={{ mt: 1.5, fontWeight: 700 }}>
          {current.title}
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.75 }}>
          {current.body}
        </Typography>

        <Stack direction="row" spacing={1} justifyContent="space-between" alignItems="center" sx={{ mt: 2 }} flexWrap="wrap" useFlexGap>
          <Button size="small" color="inherit" onClick={finish}>
            Pular guia
          </Button>
          <Stack direction="row" spacing={1}>
            {step > 0 && (
              <Button size="small" variant="outlined" onClick={() => setStep((s) => s - 1)}>
                Anterior
              </Button>
            )}
            {isLast ? (
              <Button size="small" variant="contained" onClick={finish}>
                Entendi, começar
              </Button>
            ) : (
              <Button size="small" variant="contained" onClick={() => setStep((s) => s + 1)}>
                Próximo
              </Button>
            )}
          </Stack>
        </Stack>
      </CardContent>
    </Card>
  );
}
