/**
 * Splits a lab result into the pieces the protocol actually measured.
 * The Sharpe floor is the one already used before a result can be called a
 * candidate. DSR stays absent: this protocol does not record N.
 */

import { formatDatePtBr } from './moneyPtBr';

export type QualityTone = 'ok' | 'atencao' | 'ausente';

export interface QualityComponent {
  id: 'sharpe' | 'dsr' | 'custos' | 'causal';
  label: string;
  value: string;
  detail: string;
  tone: QualityTone;
}

export interface QualityMeta {
  label: string;
  value: string;
}

export interface ResearchQualityInput {
  sharpeNet: number | null;
  netReturnPct: number | null;
  commissionBps: number | null;
  slippageBps: number | null;
  costPaidPct: number | null;
  priceBasis: string | null;
  dataSource: string | null;
  cutoff: string | null;
  model: string | null;
  futureTraining: boolean | null;
  executionDelayBars: number | null;
  assessment: string | null;
}

export interface ResearchQualityView {
  components: QualityComponent[];
  metadata: QualityMeta[];
  assessmentLabel: string | null;
}

const SHARPE_FLOOR = 0.5;

const MODEL_LABEL: Record<string, string> = {
  ridge: 'Ridge',
  random_forest: 'Random Forest',
  momentum: 'Momentum',
  zero: 'Previsão zero',
  buy_hold: 'Buy & hold',
};

function fmt(value: number, digits: number): string {
  return value.toLocaleString('pt-BR', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function sharpeComponent(input: ResearchQualityInput): QualityComponent {
  if (input.sharpeNet == null || !Number.isFinite(input.sharpeNet)) {
    return {
      id: 'sharpe',
      label: 'Sharpe líquido',
      value: '—',
      detail: 'Sem Sharpe líquido nesta tentativa.',
      tone: 'ausente',
    };
  }
  const weak = input.sharpeNet < SHARPE_FLOOR || (input.netReturnPct != null && input.netReturnPct <= 0);
  return {
    id: 'sharpe',
    label: 'Sharpe líquido',
    value: fmt(input.sharpeNet, 2),
    detail: weak
      ? 'Abaixo do critério de pesquisa (Sharpe líquido 0,50 e retorno líquido positivo).'
      : 'Dentro do critério deste protocolo. Não é evidência numa amostra nova.',
    tone: weak ? 'atencao' : 'ok',
  };
}

function dsrComponent(): QualityComponent {
  return {
    id: 'dsr',
    label: 'Sharpe deflacionado',
    value: '—',
    detail: 'Não calculado. Este protocolo não registra N de tentativas, então o Sharpe não foi deflacionado.',
    tone: 'ausente',
  };
}

function costComponent(input: ResearchQualityInput): QualityComponent {
  if (input.commissionBps == null && input.slippageBps == null) {
    return {
      id: 'custos',
      label: 'Custos',
      value: '—',
      detail: 'Comissão e slippage não foram declarados.',
      tone: 'ausente',
    };
  }
  const commission = input.commissionBps ?? 0;
  const slippage = input.slippageBps ?? 0;
  const paid = input.costPaidPct != null && Number.isFinite(input.costPaidPct)
    ? ` Custo realizado ${fmt(input.costPaidPct, 2)}% do capital inicial.`
    : '';
  if (commission + slippage <= 0) {
    return {
      id: 'custos',
      label: 'Custos',
      value: `${fmt(commission, 0)} + ${fmt(slippage, 0)} bps`,
      detail: `Custos zerados não atendem ao protocolo.${paid}`,
      tone: 'atencao',
    };
  }
  return {
    id: 'custos',
    label: 'Custos',
    value: `${fmt(commission, 0)} + ${fmt(slippage, 0)} bps`,
    detail: `Comissão e slippage por lado, já na ida.${paid}`,
    tone: 'ok',
  };
}

function causalComponent(input: ResearchQualityInput): QualityComponent {
  const timingKnown = input.futureTraining != null || input.executionDelayBars != null;
  if (!timingKnown && !input.priceBasis) {
    return {
      id: 'causal',
      label: 'Checagens causais',
      value: '—',
      detail: 'O protocolo ainda não registrou purga, embargo e atraso de execução.',
      tone: 'ausente',
    };
  }
  const futureOk = input.futureTraining === false;
  const delayOk = input.executionDelayBars != null && input.executionDelayBars >= 1;
  const adjusted = input.priceBasis === 'adjusted';
  const timingFailed = timingKnown && (!futureOk || !delayOk);
  if (timingFailed || (input.priceBasis != null && !adjusted)) {
    const bits: string[] = [];
    if (timingFailed) bits.push('O atraso de execução ou o isolamento do futuro da janela não foi confirmado.');
    if (input.priceBasis != null && !adjusted) bits.push('Preços ajustados por eventos não foram confirmados.');
    return {
      id: 'causal',
      label: 'Checagens causais',
      value: 'atenção',
      detail: bits.join(' '),
      tone: 'atencao',
    };
  }
  return {
    id: 'causal',
    label: 'Checagens causais',
    value: 'ok',
    detail: 'Sinal com atraso de execução e treino sem o futuro da janela. Preços declarados como ajustados.',
    tone: 'ok',
  };
}

export function assessmentReading(assessment: string | null): string | null {
  if (assessment === 'insufficient_evidence') return 'Leitura do protocolo: evidência insuficiente';
  if (assessment === 'candidate_for_independent_review') return 'Leitura do protocolo: candidato a revisão independente';
  return null;
}

function familyLabel(model: string | null): string {
  if (!model) return 'não informada';
  return MODEL_LABEL[model] || model;
}

function costPremise(input: ResearchQualityInput): string {
  if (input.commissionBps == null && input.slippageBps == null) return 'não declarada';
  const commission = input.commissionBps ?? 0;
  const slippage = input.slippageBps ?? 0;
  return `${fmt(commission, 0)} bps de comissão + ${fmt(slippage, 0)} bps de slippage, por lado`;
}

export function buildResearchQuality(input: ResearchQualityInput): ResearchQualityView {
  const cutoff = formatDatePtBr(input.cutoff);
  return {
    components: [sharpeComponent(input), dsrComponent(), costComponent(input), causalComponent(input)],
    metadata: [
      { label: 'Fonte', value: input.dataSource?.trim() || 'não informada' },
      { label: 'Data de corte', value: cutoff || 'não informada' },
      { label: 'Família', value: familyLabel(input.model) },
      { label: 'N de tentativas', value: 'Não registrado' },
      { label: 'Premissa de custos', value: costPremise(input) },
    ],
    assessmentLabel: assessmentReading(input.assessment),
  };
}
