import { Box, Chip, Stack, Typography } from '@mui/material';
import { buildResearchQuality, type QualityTone, type ResearchQualityInput } from '../lib/researchQuality';

const TONE_LABEL: Record<QualityTone, string> = {
  ok: 'medido',
  atencao: 'atenção',
  ausente: 'ausente',
};

const TONE_COLOR: Record<QualityTone, 'default' | 'warning'> = {
  ok: 'default',
  atencao: 'warning',
  ausente: 'default',
};

export default function ResearchQualityPanel({ input }: { input: ResearchQualityInput }) {
  const view = buildResearchQuality(input);
  return (
    <Box>
      <Typography variant="overline" color="text.secondary">Qualidade da pesquisa</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5, maxWidth: 720 }}>
        Sharpe líquido, deflação por múltiplos testes, custos e checagens causais, separados.
        Nenhum destes números é recomendação de compra ou venda.
      </Typography>
      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 1.5 }}>
        {view.components.map((component) => (
          <Box
            key={component.id}
            data-tone={component.tone}
            sx={{ p: 1.5, border: '1px solid', borderColor: 'divider', borderRadius: 'var(--atom-radius-sm)' }}
          >
            <Stack direction="row" spacing={1} sx={{ justifyContent: 'space-between', alignItems: 'center', mb: 0.5 }}>
              <Typography variant="caption" color="text.secondary">{component.label}</Typography>
              <Chip size="small" label={TONE_LABEL[component.tone]} color={TONE_COLOR[component.tone]} variant="outlined" />
            </Stack>
            <Typography variant="h6" sx={{ fontFamily: 'var(--atom-font-mono)', fontVariantNumeric: 'tabular-nums' }}>
              {component.value}
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>{component.detail}</Typography>
          </Box>
        ))}
      </Box>
      {view.assessmentLabel && (
        <Typography variant="body2" sx={{ mt: 1.5 }}>{view.assessmentLabel}. Pesquisa, sem autorização de execução.</Typography>
      )}
      <Box
        component="dl"
        sx={{
          display: 'grid',
          gridTemplateColumns: { xs: '1fr', sm: 'max-content 1fr' },
          columnGap: 2,
          rowGap: 0.5,
          m: 0,
          mt: 2,
        }}
      >
        {view.metadata.map((row) => (
          <Box key={row.label} sx={{ display: 'contents' }}>
            <Typography component="dt" variant="caption" color="text.secondary" sx={{ alignSelf: 'center' }}>{row.label}</Typography>
            <Typography component="dd" variant="body2" sx={{ m: 0 }}>{row.value}</Typography>
          </Box>
        ))}
      </Box>
    </Box>
  );
}
