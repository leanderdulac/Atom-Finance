import { Box, Button, Chip, Stack, Typography } from '@mui/material';
import { formatDatePtBr } from '../lib/moneyPtBr';
import { splitResearchToday, type ResearchTodayItem } from '../lib/researchToday';

const statusLabel: Record<string, string> = {
  running: 'Em processamento',
  failed: 'Falhou',
  completed: 'Concluído',
};

const assessmentLabel: Record<string, string> = {
  insufficient_evidence: 'Evidência insuficiente',
  candidate_for_independent_review: 'Revisão independente',
};

function whenLabel(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const day = formatDatePtBr(iso);
  const time = date.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
  return day ? `${day} ${time}` : time;
}

export default function ResearchToday({
  items,
  onOpen,
  now,
  partial = false,
}: {
  items: ResearchTodayItem[];
  onOpen: (id: string) => void;
  now?: Date;
  partial?: boolean;
}) {
  const { todays, latest } = splitResearchToday(items, now ?? new Date());
  return (
    <Box sx={{ p: 2, border: '1px solid', borderColor: 'divider', borderRadius: 'var(--atom-radius-md)' }}>
      <Typography variant="overline" color="text.secondary">Hoje na pesquisa</Typography>
      <Typography variant="h6" component="h2">O que mudou no diário</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5, maxWidth: 680 }}>
        Tentativas registradas hoje. Isto não é resumo de mercado e não indica compra ou venda.
      </Typography>
      {partial && (
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 1 }}>
          Resumo das tentativas carregadas, não do diário inteiro.
        </Typography>
      )}
      {todays.length === 0 ? (
        <Stack spacing={0.5}>
          <Typography>Nenhuma tentativa nova hoje.</Typography>
          {latest && (
            <Typography variant="body2" color="text.secondary">
              A última foi em {whenLabel(latest.created_at)}: {latest.hypothesis}
            </Typography>
          )}
        </Stack>
      ) : (
        <Stack spacing={1.25}>
          <Typography variant="body2">
            {todays.length} tentativa{todays.length === 1 ? '' : 's'} hoje
          </Typography>
          {todays.map((item) => (
            <Stack key={item.id} direction={{ xs: 'column', sm: 'row' }} spacing={1} sx={{ alignItems: { sm: 'center' } }}>
              <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap" sx={{ flex: 1, minWidth: 0 }}>
                <Chip size="small" label={statusLabel[item.status] || item.status} />
                <Chip size="small" label={item.model} />
                {item.assessment && <Chip size="small" variant="outlined" label={assessmentLabel[item.assessment] || item.assessment} />}
                <Typography variant="body2" sx={{ overflowWrap: 'anywhere' }}>{item.hypothesis}</Typography>
              </Stack>
              <Button size="small" onClick={() => onOpen(item.id)}>Abrir registro</Button>
            </Stack>
          ))}
        </Stack>
      )}
    </Box>
  );
}
