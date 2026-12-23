import type { GraphEdge } from './api'

/** Show the relation of the other end to the point the learner clicked. */
export function relationToSelection(edge: Pick<GraphEdge, 'type' | 'source' | 'target'>,
                                    selectedId: string | null): string {
  if (!selectedId || (edge.source !== selectedId && edge.target !== selectedId)) return '知识关系'
  const outgoing = edge.source === selectedId
  switch (edge.type) {
    case 'prerequisite_required': return outgoing ? '后续知识点 · 以本点为必要前置' : '必要前置 · 先学'
    case 'prerequisite_recommended': return outgoing ? '建议后续学习' : '建议前置 · 可先学'
    case 'uses': return outgoing ? '本知识点用到' : '应用本知识点'
    case 'contains': return outgoing ? '包含的内容' : '所属内容'
    case 'related': return '相关知识点'
    case 'compares': return '可对比学习'
    default: return '知识关系'
  }
}

export function experimentalPercent(value: number | null): string {
  if (value == null) return '—'
  if (value > 0.999 && value < 1) return '>99.9%'
  if (value > 0 && value < 0.001) return '<0.1%'
  return (value * 100).toFixed(1) + '%'
}
