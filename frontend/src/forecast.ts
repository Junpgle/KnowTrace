export const livePolicy = 'brier_switch_v7'

export const modelNames = {
  v2: '校准融合 v2', pooled: '共享 BKT', history: '历史正确率', fixed: '固定参数 BKT',
}
export type ForecastModel = keyof typeof modelNames
export const candidates = Object.keys(modelNames) as ForecastModel[]

export interface Decision {
  policy: string
  model: ForecastModel
  leader: ForecastModel | null
  warmup: number
  reason: 'warmup' | 'guard' | 'leader' | 'confirm' | 'recent' | 'uncertain' | 'calibrated' | 'direction' | 'tie'
  // Earlier policies may omit gates, calibration terms or weights.
  proposal?: ForecastModel
  streak?: number
  confirmations?: number
  recent_n?: number
  recent_gain?: number
  noise_floor?: number
  advantage?: number
  bias_n?: number
  bias?: number | null
  min_bias?: number
  target_weight?: number
  weight?: number
  raw_share?: number
  calibration?: number | null
  tree_share?: number
  linear?: number
  tree?: number
  attempts?: number
  v5_probability?: number
  v6_probability?: number
  corrected?: number
  reversed?: boolean
  limited?: boolean
  safety?: {
    n: number; limit: number; excess: number | null; allowance: number
    post_n: number; post_limit: number; post_excess: number | null
    changed_n?: number; changed_limit?: number; changed_excess?: number | null
    early_changes?: number; protecting?: boolean; early_room?: number; gain_share?: number
    signal_factor?: number; agreement_factor?: number
    v6_excess?: number; v6_retention?: number; margin_at_risk?: boolean
    reference_excess?: number; retention?: number; at_risk?: boolean
  }
  criteria: Record<ForecastModel, {
    brier: number | null
    cost: number
    adjusted: number | null
  }>
}

export interface SavedForecast {
  history_size: number
  p_fixed: number
  p_history: number
  p_pooled: number
  p_v2: number
  selection?: Decision & { probability: number }
}

export interface ForecastStats<M extends string = ForecastModel> {
  n: number
  correct: number
  models: Record<M, {
    brier: number | null; logloss: number | null; auc: number | null; ece: number | null
  }>
}

export interface ChoiceStats extends ForecastStats<ForecastModel | 'auto' | 'old' | 'guard' | 'v3' | 'v4' | 'v5' | 'v6'> {
  changed: number
  post_n: number
  post_delta: number | null
  post_old_delta?: number | null
  recent_five_delta?: number | null
  changed_worse: number
  changed_brier?: Record<'auto' | 'v2' | 'old' | 'guard' | 'v3' | 'v4' | 'v5' | 'v6', number | null>
  changed_reversed?: number
  changed_delta: number | null
  limited: number
  switches: number
  counts: Partial<Record<ForecastModel, number>>
  recent: ForecastModel[]
}

export interface ForecastReport extends ForecastStats {
  version: string
  cold: number
  logged: ForecastStats
  bkt: number | null
  baseline: number | null
  selection: {current: Decision; replay: ChoiceStats; logged: ChoiceStats}
}

export function forecastLabel(model: ForecastModel, weight?: number | null, policy?: string, rawShare?: number) {
  if (weight == null) return modelNames[model]
  if (model === 'v2' || weight === 0) return modelNames.v2
  const calibrated = policy === livePolicy || policy === 'brier_switch_v6' || policy === 'brier_switch_v5' || policy === 'brier_switch_v4' || policy === 'brier_switch_v3'
  return 'v2 + ' + (calibrated && rawShare !== 1 ? '校准后的' : '') + modelNames[model]
}

export function weightLabel(weight: number) {
  return weight > 0 && weight < .001 ? '不足 0.1%' : (weight * 100).toFixed(1) + '%'
}

export function explanation(decision: Decision, n: number) {
  if (decision.reason === 'warmup') {
    return '前 ' + decision.warmup + ' 次用 v2，同时记录四个模型的误差。还需 ' +
      (decision.warmup - n) + ' 次有效诊断才能比较选用。'
  }
  const candidate = modelNames[decision.proposal ?? decision.model]
  switch (decision.reason) {
    case 'confirm':
      return candidate + ' 刚刚领先。需连续领先 ' + decision.confirmations + ' 次，目前仍用 v2。'
    case 'recent':
      return candidate + ' 整体领先，但最近 ' + decision.recent_n + ' 次的误差没有低于 v2，暂用 v2。'
    case 'uncertain':
      return candidate + ' 的历史优势还不足以排除短期波动，暂用 v2。'
    case 'calibrated':
      return '最近 ' + decision.bias_n + ' 次的实际正确率与 v2 平均预测相差不到 ' +
        Math.round(100 * (decision.min_bias ?? 0)) + ' 个百分点，保留 v2。'
    case 'tie':
      return '候选与 v2 的概率几乎相同，本题沿用 v2。'
    case 'direction':
      return candidate + ' 对这道题的预测无法纠正 v2 近期的偏差，保留 v2。'
  }
  if (decision.model !== 'v2' && decision.target_weight != null) {
    const direction = (decision.bias ?? 0) > 0 ? '低估' : '高估'
    const change = (decision.bias ?? 0) > 0 ? '更高' : '更低'
    const lead = candidate + ' 持续领先，v2 近期' + direction + '了答对概率。'
    if (decision.raw_share != null) {
      const protection = decision.safety?.margin_at_risk
        ? '本题接近此前累计收益的保护边界，系统同时核对答对和答错的影响。'
        : decision.safety?.at_risk
        ? '沿用 v5 时，一次预测失误可能抵消此前相对 v2 的优势，本题已缩小调整幅度。'
        : ''
      if (decision.raw_share === 1) {
        const prefix = '平滑后的历史正确率不超过 10% 或不低于 90%，保留原候选的概率。'
        const message = decision.weight == null
          ? '若本题调整，候选最多占 ' + (decision.target_weight * 100).toFixed(1).replace(/\.0$/, '') + '%。'
          : '本题候选占 ' + weightLabel(decision.weight) + (decision.limited ? '，已按误差上限调低权重。' : '，其余由 v2 提供。')
        return lead + prefix + message + protection
      }
      if (decision.weight == null || decision.corrected == null || decision.calibration == null) {
        return lead + '先检查本题的候选方向，再结合知识点练习记录校准。校准后可能改变方向。'
      }
      const shift = decision.reversed ? '校准后相对 v2 的调整方向发生了变化。' : ''
      const limited = decision.limited ? '误差额度限制了本次调整幅度。' : ''
      const signal = decision.safety?.signal_factor ?? 1
      const agreement = decision.safety?.agreement_factor ?? 1
      const reasons = [
        signal < 1 ? '校准结果对本次调整的支持较弱' : '',
        agreement < 1 ? '两种估计对调整方向意见不一' : '',
      ].filter(Boolean)
      const caution = reasons.length
        ? reasons.join('，') + ((decision.policy === livePolicy || decision.policy === 'brier_switch_v6') ? '，v5 的参考额度降至原来的 ' : '，本题的误差额度降至原来的 ') + weightLabel(signal * agreement) + '。'
        : ''
      const detail = decision.tree != null && decision.linear != null && decision.tree_share != null
        ? '历史校准估计 ' + (decision.linear * 100).toFixed(2) + '%，练习模式估计 ' +
          (decision.tree * 100).toFixed(2) + '%，后者占校准部分的 ' + weightLabel(decision.tree_share) + '。'
        : ''
      return lead + detail + '原候选占 ' + weightLabel(decision.raw_share) +
        '，其余采用校准模型估计的 ' + (100 * decision.calibration).toFixed(2) +
        '%。合成后的候选概率为 ' + (100 * decision.corrected).toFixed(2) +
        '%，在最终预测中占 ' + weightLabel(decision.weight) + '。' + shift + caution + limited + protection
    }
    if (decision.weight == null) {
      return lead + '只在候选预测' + change + '时混合，两者各占一半，必要时降低候选权重。'
    }
    return lead + '本题' + candidate + ' 占 ' + weightLabel(decision.weight) +
      (decision.limited ? '，已按误差上限调低权重。' : '，其余由 v2 提供。')
  }
  if (decision.reason === 'guard' && decision.leader) {
    return modelNames[decision.leader] + ' 的历史误差最低。考虑样本量后，选用' +
      modelNames[decision.model] + '。'
  }
  return modelNames[decision.model] + ' 的历史误差和调整后的选模分数均为最低。'
}

export function relativeChange(stats: ChoiceStats) {
  const baseline = stats.models.v2.brier
  const value = stats.models.auto.brier
  if (value == null || baseline == null) return ''
  if (value === baseline) return '自动选模与始终使用 v2 的 Brier 相同。'
  if (baseline === 0) return '始终使用 v2 的 Brier 更低。'
  const diff = (value - baseline) / baseline
  if (Math.abs(diff) < .0005) return '自动选模与始终使用 v2 的 Brier 接近。'
  return '与始终使用 v2 相比，自动选模的 Brier ' + (diff < 0 ? '降低' : '增加') +
    (Math.abs(diff) * 100).toFixed(1) + '%。'
}
