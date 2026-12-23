import { experimentalPercent, relationToSelection } from './learningLabels.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { explanation, forecastLabel, weightLabel, relativeChange, type Decision, type ChoiceStats } from './forecast.ts'

function compare(baseline: number | null, chosen: number | null) {
  const metric = { brier: baseline, logloss: null, auc: null, ece: null }
  const stats: ChoiceStats = {
    n: 1, correct: 1, changed: 0, post_n: 0, post_delta: null, changed_worse: 0, changed_delta: null, limited: 0, switches: 0, counts: {}, recent: [],
    models: { old: metric, guard: metric, v3: metric, v4: metric, v5: metric, v6: metric, auto: { ...metric, brier: chosen }, v2: metric, pooled: metric, history: metric, fixed: metric },
  }
  return relativeChange(stats)
}

test('selection comparison describes improvements and regressions symmetrically', () => {
  assert.match(compare(.2, .18), /降低10.0%/)
  assert.match(compare(.2, .22), /增加10.0%/)
  assert.match(compare(.2, .2), /相同/)
  assert.match(compare(.2, .200001), /接近/)
})

test('avoids false gains when no comparison or zero error', () => {
  assert.equal(compare(null, null), '')
  assert.match(compare(0, .1), /v2 的 Brier 更低/)
  assert.match(compare(0, 0), /相同/)
})

test('explains the warmup, raw leader and protected choice separately', () => {
  const item = { cost: 0, brier: null, adjusted: null }
  const state: Decision = {
    model: 'v2', leader: null, warmup: 10, reason: 'warmup', policy: 'test',
    criteria: { v2: item, pooled: item, fixed: item, history: item },
  }
  assert.match(explanation(state, 9), /还需 1 次/)
  assert.match(explanation({ ...state, reason: 'guard', leader: 'history' }, 12), /历史正确率.*选用校准融合 v2/)
  assert.match(explanation({ ...state, reason: 'leader', model: 'pooled', leader: 'pooled' }, 18), /共享 BKT.*均为最低/)
})

test('distinguishes the item-level mixture from the old single-model archive', () => {
  assert.equal(forecastLabel('pooled'), '共享 BKT')
  assert.equal(forecastLabel('pooled', .5), 'v2 + 共享 BKT')
  assert.equal(forecastLabel('history', 0), '校准融合 v2')
  assert.equal(forecastLabel('v2', 0), '校准融合 v2')
  assert.equal(weightLabel(.0005), '不足 0.1%')
})

test('explains pending switches, bias and the actual capped weight', () => {
  const item = { cost: 0, brier: .1, adjusted: .12 }
  const d: Decision = {
    model: 'v2', leader: 'pooled', warmup: 10, reason: 'confirm', policy: 'brier_guard_v2',
    criteria: { v2: item, pooled: item, fixed: item, history: item },
    proposal: 'pooled', confirmations: 2, recent_n: 5, bias_n: 10, min_bias: .1, bias: -.15,
  }
  assert.match(explanation(d, 16), /连续领先 2 次/)
  assert.match(explanation({...d, reason:'recent'}, 16), /最近 5 次/)
  assert.match(explanation({...d, reason:'uncertain'}, 16), /波动/)
  assert.match(explanation({...d, reason:'calibrated'}, 16), /10 个百分点/)
  assert.match(explanation({...d, reason:'direction'}, 16), /这道题/)
  const active: Decision = {...d, model:'pooled', reason:'leader', target_weight:.5}
  assert.match(explanation(active, 16), /高估.*更低/)
  assert.match(explanation({...active, bias:.2, weight:.178, limited:true}, 16), /低估.*17.8%.*调低/)
})

test('distinguishes a recalibrated estimate from the original protected blend', () => {
  assert.equal(forecastLabel('pooled', .4, 'brier_guard_v2'), 'v2 + 共享 BKT')
  assert.equal(forecastLabel('pooled', .4, 'brier_switch_v3'), 'v2 + 校准后的共享 BKT')
  assert.equal(forecastLabel('v2', 0, 'brier_switch_v3'), '校准融合 v2')
  const item = { cost: 0, brier: .1, adjusted: .12 }
  const d: Decision = {
    policy:'brier_switch_v3', model:'pooled', reason:'leader', leader:'pooled', warmup:10,
    criteria:{v2:item,pooled:item,history:item,fixed:item}, bias:.13,
    raw_share:.4, target_weight:.5,
  }
  assert.match(explanation(d, 18), /校准后可能改变方向/)
  const text = explanation({...d, calibration:.6, corrected:.72, weight:.1, reversed:true, limited:true},18)
  assert.match(text, /40.0%.*60.00%.*72.00%.*10.0%.*方向发生了变化.*限制/)
  assert.match(explanation({...d, model:'v2', reason:'tie'},18), /沿用 v2/)
})

test('one-sided histories keep the uncalibrated candidate and still show the safety cap', () => {
  assert.equal(forecastLabel('pooled', .092, 'brier_switch_v3', 1), 'v2 + 共享 BKT')
  const item = { cost: 0, brier: .1, adjusted: .12 }
  const current: Decision = {
    policy:'brier_switch_v3', model:'pooled', reason:'leader', leader:'pooled', warmup:10,
    criteria:{v2:item,pooled:item,history:item,fixed:item}, bias:.13,
    raw_share:1, target_weight:.5,
  }
  assert.match(explanation(current, 16), /平滑.*10%.*90%.*保留原候选.*50%/)
  const text = explanation({...current, calibration:null, weight:.092, limited:true}, 16)
  assert.match(text, /保留原候选.*9.2%.*调低/)
  assert.doesNotMatch(text, /校准模型估计/)
})

test('v4 separates practice calibration, the raw share and the weight actually used', () => {
  const item = { cost: 0, brier: .1, adjusted: .12 }
  const d: Decision = {
    policy:'brier_switch_v4', model:'pooled', reason:'leader', leader:'pooled', warmup:10,
    criteria:{v2:item,pooled:item,history:item,fixed:item}, bias:-.18,
    raw_share:.15, target_weight:.65, linear:.71, tree:.59, tree_share:.75,
    calibration:.62, corrected:.605, weight:.08, limited:true,
  }
  assert.equal(forecastLabel('pooled', .08, d.policy, d.raw_share), 'v2 + 校准后的共享 BKT')
  assert.equal(forecastLabel('pooled', .08, d.policy, 1), 'v2 + 共享 BKT')
  assert.match(explanation(d, 33), /71.00%.*59.00%.*75.0%.*15.0%.*62.00%.*60.50%.*8.0%/)
  assert.doesNotMatch(explanation({...d,raw_share:1},33), /练习模式估计/)
})

test('v5 shows how a weak or conflicting correction narrows the error allowance', () => {
  const item = { cost: 0, brier: .1, adjusted: .12 }
  const safety = { n: 40, post_n: 20, post_excess: -.001, excess: -.0005, limit:.002, post_limit:.005, allowance:.0008 }
  const d: Decision = {
    policy:'brier_switch_v5', model:'pooled', reason:'leader', leader:'pooled', warmup:10,
    criteria:{v2:item,pooled:item,history:item,fixed:item}, bias:-.18,
    raw_share:.04, target_weight:.70, linear:.71, tree:.59, tree_share:.75,
    calibration:.62, corrected:.605, weight:.08, limited:true,
    safety: {...safety, agreement_factor:.2, signal_factor:.5},
  }
  assert.equal(forecastLabel('pooled', d.weight, d.policy, d.raw_share), 'v2 + 校准后的共享 BKT')
  assert.match(explanation(d, 40), /75.0%.*4.0%.*8.0%.*支持较弱.*意见不一.*10.0%.*限制/)
  assert.doesNotMatch(explanation({...d, safety}, 40), /支持较弱|意见不一|额度降至/)
  assert.doesNotMatch(explanation({...d, raw_share:1}, 40), /额度降至|练习模式估计/)
})

test('v6 distinguishes the individual decision from the maximum course weight and the v5 archive', () => {
  const item = { cost: 0, brier: .1, adjusted: .12 }
  const current: Decision = {
    policy:'brier_switch_v6', model:'pooled', reason:'leader', leader:'pooled', warmup:10,
    criteria:{v2:item,pooled:item,history:item,fixed:item}, bias:.13,
    raw_share:1, target_weight:.675,
  }
  assert.match(explanation(current, 16), /最多占 67.5%/)
  const safety = { n: 16, post_n: 5, post_excess: -.001, excess: -.0005, limit:.002, post_limit:.005, allowance:.0008, at_risk:true }
  const single = {...current, weight:.0636, limited:true, safety, v5_probability:.9413}
  assert.match(explanation(single, 16), /6.4%.*沿用 v5.*缩小/)
  assert.doesNotMatch(explanation({...single, safety:{...safety,at_risk:false}}, 16), /缩小/)
  const calibrated = {...single, raw_share:.04, corrected:.71, calibration:.7,
    safety:{...safety, signal_factor:.5, agreement_factor:.2}}
  assert.match(explanation(calibrated, 16), /v5 的参考额度.*10.0%.*缩小/)
  assert.equal(forecastLabel('pooled', .2, calibrated.policy, .04), 'v2 + 校准后的共享 BKT')
  assert.equal(forecastLabel('pooled', .2, 'brier_switch_v5', .04), 'v2 + 校准后的共享 BKT')
})

test('graph labels preserve prerequisite direction in both views', () => {
  const edge = { type:'prerequisite_required', source:'bits', target:'mask' } as const
  assert.match(relationToSelection(edge, 'mask'), /^必要前置/)
  assert.match(relationToSelection(edge, 'bits'), /^后续知识点/)
  assert.equal(relationToSelection(edge, null), '知识关系')
  const advice = { ...edge, type:'prerequisite_recommended' } as const
  assert.match(relationToSelection(advice, 'bits'), /后续/)
  assert.match(relationToSelection(advice, 'mask'), /前置/)
})

test('experimental mastery avoids rounding a probability to certainty', () => {
  assert.equal(experimentalPercent(null), '—')
  assert.equal(experimentalPercent(.9998), '>99.9%')
  assert.equal(experimentalPercent(.0001), '<0.1%')
  assert.equal(experimentalPercent(.443), '44.3%')
})
