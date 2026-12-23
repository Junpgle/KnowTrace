import type { ForecastModel, ForecastReport, SavedForecast } from './forecast'
export type { ForecastStats } from './forecast'
/** Typed, same-origin API client. Vite proxies /api to FastAPI during local development. */

export type RelationType = 'prerequisite_required' | 'prerequisite_recommended'
  | 'related' | 'uses' | 'compares'

export interface RelationLive {
  job_id: string
  status: string
  phase: 'awaiting_first_token' | 'streaming' | 'validated' | 'failed' | 'not_streaming'
  group_index: number
  total_groups: number
  group_size: number
  text: string
  received_chars: number
  truncated: boolean
  stream_supported: boolean
}
export interface RelationBatch {
  id: string
  course_id: string
  provider: AIProviderId
  per_focus: number
  mode: 'single' | 'grouped' | 'bridge'
  group_size: number
  total: number
  next_index: number
  completed: number
  total_points: number
  completed_points: number
  remaining_requests: number
  estimated_request_count: number
  skipped: number
  created_relations: number
  warning_count: number
  status: 'running' | 'stopping' | 'stopped' | 'interrupted' | 'succeeded'
  last_error: string | null
  current_focus: string | null
  progress: number
  created_at: string
  updated_at: string
}
export interface BridgePreview {
  eligible: number
  actual_chapters: number
  unassigned_points: number
  source_documents: number
  already_compared_pairs: number
  candidate_groups: number
  participating_points: number
  note: string
}
export interface RelationBulkPreview {
  types: { relation_type: RelationType; total: number; missing_evidence: number; visual: number }[]
  total: number
}

export interface RelationSummary {
  id: string
  source_kp_id: string
  target_kp_id: string
  source_name: string
  target_name: string
  relation_type: RelationType
  rationale: string
  review_status: 'pending' | 'approved' | 'rejected'
  sources: SourceEvidence[]
}

export interface RelationTaskOptions {
  focus_id: string
  target_id?: string | null
  count: number
}

export interface RelationImportResult {
  created: number
  relation_ids: string[]
  warnings: string[]
  review_status: 'pending'
  origin: 'external' | 'api'
  provider?: string
  tool_calls?: number
  retrieved_chunks?: number
  usage?: { total_tokens?: number; prompt_tokens?: number; completion_tokens?: number }
}

export interface StudyPath {
  course_id: string
  items: {
    id: string
    name: string
    mastery: number | null
    display_mastery?: number | null
    observations: number
    rank: number
  }[]
  total: number
  required_edges: number
  method: string
  notice: string
}

export interface Chapter {
  id: string
  course_id: string
  parent_chapter_id: string | null
  title: string
  ordinal: number
}

export interface GraphNode {
  id: string
  kind: 'course' | 'chapter' | 'knowledge' | 'group'
  name: string
  chapter_id: string | null
  summary: string | null
  difficulty: number | null
  review_status: 'pending' | 'approved' | 'rejected'
  mastery: number | null
  display_mastery?: number | null
  observations: number
  source_count: number
  question_count: number
  virtual: boolean
  suggested_chapter_id?: string | null
  suggestion_support?: number
  suggestion_total?: number
}

export interface GraphEdge {
  id: string
  source: string
  target: string
  type: 'contains' | 'prerequisite_required' | 'prerequisite_recommended'
    | 'related' | 'uses' | 'compares'
  structural: boolean
  verified: boolean
  rationale: string | null
}

export interface KnowledgeGraph {
  course_id: string
  course_name: string
  nodes: GraphNode[]
  edges: GraphEdge[]
  stats: {
    total_knowledge_points: number
    shown_knowledge_points: number
    approved_points: number
    pending_points: number
    mastery_estimated_points: number
    approved_semantic_edges: number
    unclassified_points: number
    suggested_chapter_points: number
    truncated: boolean
    limit: number
  }
  notice: string
}

export interface PDFSourceChapterDocument {
  document_id: string
  filename: string
  suggested_title: string
  matching_chapter_id: string | null
  linked_unclassified: number
  single_source_points: number
}

export interface PDFSourceChapterPreview {
  unclassified_points: number
  pdf_documents: number
  documents: PDFSourceChapterDocument[]
  no_source_points: number
  multi_document_points: number
  points_with_other_documents: number
  single_pdf_points: number
  note: string
}

export interface PDFSourceChapterMapping {
  document_id: string
  chapter_id?: string
  chapter_title?: string
}

export interface PDFSourceChapterResult {
  assigned_points: number
  created_chapters: { id: string; title: string }[]
  skipped_ambiguous: number
  skipped_unmapped_or_no_source: number
  remaining_unclassified: number
  preserved_review_status: boolean
}

export interface Course {
  id: string
  title: string
  description: string | null
  code: string | null
  created_at: string
}

export interface QuestionQuality {
  course_id: string
  chapter_id: string | null
  approved_points: number
  covered_points: number
  diagnosable_points: number
  pending_only_points: number
  uncovered_points: number
  coverage: number
  latest_questions: {
    total:number; approved:number;pending:number;draft:number;rejected:number
    diagnostic:number;approved_diagnostic:number;composite:number;without_source:number;visual_evidence:number
    duplicate_stems:number
  }
  chapters: {
    chapter_id:string|null; chapter:string;approved_points:number
    covered_points:number;diagnosable_points:number;coverage:number
  }[]
  uncovered_sample: {
    id:string;name:string;chapter_id:string|null
    pending:number;approved:number;diagnostic:number
  }[]
  disclaimer:string
}
export interface QMatrixPage {
  total:number;offset:number;limit:number;note:string
  items: {
    question_version_id:string
    question_type:'single_choice'|'true_false'
    difficulty:number;concept_count:number
    knowledge_points:{knowledge_point_id:string;is_primary:boolean}[]
  }[]
}

export interface QuestionBatchPreview {
  eligible: number
  approved_covered: number
  pending_covered: number
  uncovered: number
  excluded: number
  estimated_groups: number
  preview_groups: { bucket: string; ids: string[]; names: string[] }[]
  note: string
}
export type QuestionBatchStatus =
  'queued' | 'running' | 'stopping' | 'stopped' | 'interrupted' | 'succeeded'
export interface QuestionBatch {
  id: string
  course_id: string
  status: QuestionBatchStatus
  last_error: string | null
  created_at: string
  options: {
    provider: AIProviderId
    chapter_id: string | null
    group_size: number
    max_groups: number
    questions_per_group: number
    question_types: ('single_choice' | 'multiple_choice' | 'true_false' | 'short_answer')[]
  }
  total_groups: number
  completed_groups: number
  created_questions: number
  warning_count: number
  progress: number
  units: {
    id: string; ordinal: number; status: 'pending' | 'running' | 'failed' | 'succeeded'
    knowledge_point_ids: string[]; created_questions: number
    warning_count: number; last_error: string | null
  }[]
}
export interface QuestionBatchRequest {
  provider: AIProviderId
  chapter_id: string | null
  group_size: number
  max_groups: number
  questions_per_group: number
  question_types: ('single_choice' | 'multiple_choice' | 'true_false' | 'short_answer')[]
  confirmed: boolean
}

export interface QuestionBulkApprovalCandidate {
  id: string
  stem: string
  version_no: number
  question_type: 'single_choice' | 'multiple_choice' | 'true_false' | 'short_answer'
  chapter_id: string | null
  knowledge_count: number
  source_count: number
  eligible: boolean
  issues: string[]
}
export interface QuestionBulkApprovalPreview {
  total: number
  eligible: number
  flagged: number
  questions: QuestionBulkApprovalCandidate[]
  warning: string
}
export interface QuestionBulkApprovalResult {
  applied: string[]
  skipped: {id: string; reason: string}[]
}

export interface QuestionSummary {
  version_id: string
  question_id: string
  version_no: number
  question_type: 'single_choice' | 'multiple_choice' | 'true_false' | 'short_answer'
  stem: string
  difficulty: number
  review_status: 'draft' | 'pending' | 'approved' | 'rejected'
  primary_knowledge_point_id: string | null
}

export interface QuizAnswerResult {
  mastery?: {before:number; after:number}
  forecast?: SavedForecast
  answer_id: string
  response: string | boolean | string[]
  is_correct: boolean | null
  correct_answer: string | boolean | string[]
  explanation: string | null
  answered_at: string
  elapsed_ms?: number | null
}

export interface QuizItem {
  difficulty: number
  quiz_item_id: string
  position: number
  question_version_id: string
  primary_knowledge_point_id: string
  selection_reason?: string | null
  question_type: 'single_choice' | 'multiple_choice' | 'true_false' | 'short_answer'
  stem: string
  options: Record<string, string>
  answered: boolean
  provisional?: boolean
  submitted_response?: string | boolean | string[]
  evaluation?: ShortAnswerEvaluation | null
  result?: QuizAnswerResult
}

export interface ShortAnswerEvaluation {
  mode: 'self' | 'ai'
  verdict: 'learned' | 'not_learned' | 'uncertain'
  feedback: string
  diagnostic?: boolean
}
export interface QuizSession {
  requested: number
  id: string
  course_id: string
  mode: 'normal' | 'adaptive'
  status: 'active' | 'completed' | 'cancelled'
  blind_pending?: boolean
  started_at: string
  finished_at: string | null
  total: number
  answered: number
  correct: number | null
  objective_total?: number
  subjective_total?: number
  evaluated_subjective?: number | null
  items: QuizItem[]
}

export interface MasterySnapshot {
  model: string
  before: number
  posterior: number
  after: number
}

export interface AnswerFeedback {
  forecast?: SavedForecast
  answer_id: string
  quiz_item_id: string
  response: string | boolean | string[]
  is_correct?: boolean | null
  correct_answer?: string | boolean | string[]
  explanation?: string | null
  knowledge_point_id?: string
  deferred?: boolean
  mastery: MasterySnapshot | null
  diagnostic: boolean
  answered_at: string
}

export interface KnowledgeReport {
  knowledge_point_id: string
  canonical_name: string
  p_mastery: number | null
  observations: number | null
  answered: number
  correct: number
  accuracy: number | null
  review_status?: 'pending' | 'approved' | 'rejected'
  distinct_questions: number
  practice_days: number
  practice_sessions: number
  last_practiced_at: string | null
  evidence_level: 'unobserved' | 'limited' | 'repeated'
  display_mastery: number | null
}

export interface LearningReport {
  insights?: Insights
  course_id: string
  user_id: string
  sessions: number
  answered: number
  correct: number
  accuracy: number | null
  mastery_model: string
  evidence_summary?: {
    approved_points: number
    observed_points: number
    repeated_evidence_points: number
    unobserved_points: number
    observation_coverage: number | null
    minimum_evidence: {observations: number; distinct_questions: number; practice_days: number}
    note: string
  }
  provisional_answers?: number
  bkt_warning: string
  knowledge_points: KnowledgeReport[]
}


export interface DocumentUploadResult {
  id: string
  course_id: string
  filename: string
  total_pages: number
  chunks: number
  status: 'ready'
}

export interface DocumentPageQuality {
  page: number
  extracted_characters_approx: number
  needs_review: boolean
  reason: 'no_text' | 'low_text' | null
}
export interface DocumentQuality {
  document_id: string
  filename: string
  total_pages: number
  pages_needing_review: number
  warning: string
  pages: DocumentPageQuality[]
}
export interface DocumentChunk {
  id: string
  chunk_index: number
  page_start: number
  page_end: number
  content_kind: string
  content_text: string
}
export interface ExtractKnowledgeResult {
  job_id: string
  created: number
  reused: number
  created_ids: string[]
  review_status: 'pending'
  vision_pages: number[]
  skipped_sparse_pages: number[]
  warnings: string[]
}
export interface CourseDocument {
  id: string
  original_filename: string
  total_pages: number
  status: string
  created_at: string
}
export interface ExternalPrompt {
  prompt: string
  privacy_warning: string
  requires_review: boolean
  source_chunks?: number
  available_pages?: number[]
  skipped_pages?: number[]
}
export interface ExternalQuestionImportResult {
  job_id: string
  created: number
  question_version_ids: string[]
  review_status: 'pending'
  origin: 'manual_external'
  warnings: string[]
}
export interface ExternalKnowledgeImportResult {
  job_id: string
  created: number
  reused: number
  created_ids: string[]
  review_status: 'pending'
  skipped_pages: number[]
  origin: 'manual_external'
  warnings: string[]
}

export interface DirectApprovalPoint {
  id: string
  canonical_name: string
  review_status: 'pending'
  source_count: number
  has_visual: boolean
  duplicate_name: boolean
  ai_generated: boolean
  eligible: boolean
}
export interface DirectApprovalPreview {
  points: DirectApprovalPoint[]
  eligible: number
  ai_generated: number
  visual: number
  missing_evidence: number
}
export type KnowledgeAIRecommendation = 'approve' | 'revise' | 'reject'
export interface KnowledgeAIReview {
  id: string
  course_id: string
  knowledge_point_id: string
  provider: string
  model: string
  fingerprint: string
  recommendation: KnowledgeAIRecommendation
  confidence: 'high' | 'medium' | 'low'
  rationale: string
  issues: string[]
  evidence_chunk_id: string | null
  evidence_quote: string | null
  verified_text: boolean
  source_kind: string | null
  stale: boolean
  created_at: string
}
export interface KnowledgeAIReviewBatch {
  id: string
  course_id: string
  provider: AIProviderId
  next_index: number
  completed: number
  total: number
  errors: number
  status: 'running' | 'stopping' | 'stopped' | 'interrupted' | 'succeeded'
  last_error: string | null
  progress: number
  created_at: string
  updated_at: string
}
export interface TaskNotification {
  id: string
  task_id: string
  course_id: string
  document_id: string
  filename: string
  level: 'success' | 'error' | 'info'
  title: string
  message: string
  is_read: number
  created_at: string
}
export interface TaskCenter {
  tasks: (BatchExtraction & { filename: string; course_name: string })[]
  notifications: TaskNotification[]
  unread_count: number
  concurrency_limit: number
}
export type BatchStatus = 'running' | 'stopping' | 'stopped' | 'interrupted' | 'succeeded' | 'failed'
export interface BatchExtraction {
  id: string
  course_id: string
  document_id: string
  provider: AIProviderId
  pages_per_batch: number
  include_visual: number
  next_page: number
  total_pages: number
  range_start: number
  range_end: number | null
  work_stage: 'queued' | 'extracting' | 'idle'
  in_flight_start: number | null
  in_flight_end: number | null
  in_flight_started_at: string | null
  page_count: number
  mode: 'all' | 'range'
  completed_pages: number
  created_points: number
  reused_points: number
  skipped_pages: number
  status: BatchStatus
  last_error: string | null
  created_at: string
  updated_at: string
  progress: number
  stop_note: string
}
export interface AISettings {
  default: 'ollama' | 'mimo'
  providers: AIProviderInfo[]
  security: string
  mimo_key_configured: boolean
  mimo_key_source: string
  ollama_url: string
  ollama_text_model: string
  ollama_vision_model: string
  mimo_model: string
}
export interface AISettingsPatch {
  default_provider?: 'ollama' | 'mimo'
  mimo_model?: 'mimo-v2.6-flash' | 'mimo-v2.6-pro'
  mimo_api_key?: string
  clear_mimo_key?: boolean
  ollama_url?: string
  ollama_text_model?: string
  ollama_vision_model?: string
}

export type AIProviderId = 'default' | 'ollama' | 'mimo'

export interface AIProviderInfo {
  id: 'ollama' | 'mimo'
  label: string
  model: string
  available: boolean
  vision_model: string
  function_calling: boolean
}
export interface AIProviderStatus {
  default: 'ollama' | 'mimo'
  providers: AIProviderInfo[]
  security: string
}

export type ReviewStatus = 'pending' | 'approved' | 'rejected'

export interface SourceEvidence {
  chunk_id: string
  document_id: string
  original_filename: string
  page_start: number
  page_end?: number
  content_kind: 'text' | 'figure_description' | 'table' | 'mixed'
  evidence_note: string | null
  source_section_title?: string | null
  source_provider?: string | null
  source_url?: string | null
  source_license?: string | null
}

export interface HfutSourceCourse {
  id: string
  name: string
  semester: string
  chapter_count: number
  source_url: string
  repository_url: string
  license: string
}
export interface HfutSourceChapterPreview {
  id: string
  title: string
  point_count: number
  new_points: number
  duplicate_points: number
  changed_points: number
  unchanged_points: number
}
export interface HfutSourceImportPreview {
  source_course_id: string
  source_course_name: string
  source_semester: string
  source_url: string
  license: string
  source_revision: string
  already_imported: boolean
  chapter_count: number
  total_points: number
  new_points: number
  duplicate_points: number
  changed_points: number
  unchanged_points: number
  missing_points: number
  chapters: HfutSourceChapterPreview[]
  note: string
}
export interface HfutSourceImportResult {
  source_course_id: string
  source_course_name: string
  created_points: number
  reused_points: number
  refreshed_sources: number
  created_chapters: number
  missing_upstream_points: number
  source_revision: string
  preserved_local_edits: boolean
  message: string
}

export interface KnowledgePoint {
  id: string
  course_id: string
  chapter_id: string | null
  canonical_name: string
  summary: string | null
  difficulty: number | null
  review_status: ReviewStatus
}

export interface KnowledgePointDetail extends KnowledgePoint {
  sources: SourceEvidence[]
  created_job_id: string | null
}

export type CognitiveSkill = 'recall' | 'application' | 'reasoning' | null
export interface QuestionVersion {
  skill: CognitiveSkill
  id: string
  question_id: string
  version_no: number
  question_type: 'single_choice' | 'multiple_choice' | 'true_false' | 'short_answer'
  stem: string
  options: Record<string, string>
  correct_answer: string | boolean | string[]
  explanation: string | null
  difficulty: number
  review_status: 'draft' | ReviewStatus
  approved_at: string | null
  sources: SourceEvidence[]
  knowledge_points: { knowledge_point_id: string; is_primary: number }[]
}

export interface GenerationResult {
  job_id: string
  provider?: string
  model?: string
  tool_calls?: number
  retrieved_chunks?: number
  usage?: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number }
  created: number
  question_version_ids: string[]
  review_status: 'pending'
  warnings: string[]
}

export interface QuestionRevision {
  stem?: string
  options?: Record<string, string>
  correct_answer?: string | boolean | string[]
  explanation?: string
  difficulty?: number
}

export function documentPagePreviewUrl(documentId: string, page: number): string {
  return base + '/api/documents/' + encodeURIComponent(documentId) +
    '/pages/' + encodeURIComponent(String(page)) + '/preview'
}
export function sourcePreviewUrl(source: SourceEvidence): string {
  return documentPagePreviewUrl(source.document_id, source.page_start)
}

const base = (import.meta.env.VITE_API_BASE ?? '').replace(/\/$/, '')

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
    this.name = 'ApiError'
  }
}

export interface Profile { id: string; name: string }

// One immutable identity per page lifetime. Switching reloads the tab, so a
// late answer, tutor response or graph fetch cannot populate a different profile.
const profileKey = 'knowtrace:active-profile'
export const activeProfileId = sessionStorage.getItem(profileKey) || 'local'
export function selectProfile(id: string) {
  sessionStorage.setItem(profileKey, id)
  window.location.reload()
}
export function scopedKey(key: string) {
  return activeProfileId === 'local' ? 'knowtrace:' + key : 'knowtrace:' + activeProfileId + ':' + key
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(base + path, {
      ...options,
      headers: {
        Accept: 'application/json',
        'X-KnowTrace-Profile': activeProfileId,
        ...(options.body && !(options.body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}),
        ...options.headers,
      },
    })
  } catch {
    throw new ApiError(0, '无法连接后端。请确认 FastAPI 正在 127.0.0.1:8000 运行。')
  }
  if (!response.ok) {
    let detail: unknown
    try {
      const payload: { detail?: unknown } = await response.json()
      detail = payload.detail
    } catch {
      detail = undefined
    }
    const message = typeof detail === 'string' ? detail : ({
      404: '找不到相应记录，请刷新重试。',
      413: '文件超过 30 MiB 上限。',
      415: '不支持此文件类型。仅接受 PDF 和 PPTX。',
      502: '模型调用或回复解析失败，请检查后端日志。',
      409: '当前操作与已有状态冲突，请刷新后重试。',
      422: '提交的数据不符合要求。',
      503: '后端暂时无法提供服务。',
    } as Record<number, string>)[response.status] || '请求失败，请稍后重试。'
    throw new ApiError(response.status, message)
  }
  return await response.json() as T
}

export const api = {
  profiles: () => request<Profile[]>('/api/profiles'),
  createProfile: (name: string) => request<Profile>('/api/profiles', { method: 'POST', body: JSON.stringify({name}) }),
  directApprovalPreview: (courseId: string) =>
    request<DirectApprovalPreview>('/api/courses/'+encodeURIComponent(courseId)+'/knowledge-points/bulk-approval-preview'),
  directBulkApprove: (courseId: string, ids: string[]) =>
    request<{applied:string[];skipped:{id:string;reason:string}[]}>(
      '/api/courses/'+encodeURIComponent(courseId)+'/knowledge-points/bulk-approve',
      {method:'POST',body:JSON.stringify({confirmed:true,bypass_ai_review:true,point_ids:ids})}),
  reviewKnowledgeWithAI: (id: string, provider: AIProviderId = 'default') =>
    request<KnowledgeAIReview>('/api/knowledge-points/' + encodeURIComponent(id) + '/ai-review',
      { method: 'POST', body: JSON.stringify({ provider }) }),
  knowledgeAIReviews: (courseId: string) =>
    request<KnowledgeAIReview[]>('/api/courses/' + encodeURIComponent(courseId) + '/ai-knowledge-reviews'),
  applyKnowledgeAIReviews: (courseId: string, reviewIds: string[]) =>
    request<{ applied: string[]; skipped: { id: string; reason: string }[] }>(
      '/api/courses/' + encodeURIComponent(courseId) + '/ai-knowledge-reviews/apply',
      { method: 'POST', body: JSON.stringify({ confirmed: true, review_ids: reviewIds }) }),
  knowledgeAIReviewBatches: (courseId: string) =>
    request<KnowledgeAIReviewBatch[]>('/api/courses/' + encodeURIComponent(courseId) + '/ai-review-batches'),
  startKnowledgeAIReviewBatch: (courseId: string, provider: AIProviderId, limit = 200) =>
    request<KnowledgeAIReviewBatch>('/api/courses/' + encodeURIComponent(courseId) + '/ai-review-batches',
      { method: 'POST', body: JSON.stringify({ provider, limit }) }),
  stopKnowledgeAIReviewBatch: (id: string) =>
    request<KnowledgeAIReviewBatch>('/api/ai-review-batches/' + encodeURIComponent(id) + '/stop',
      { method: 'POST' }),
  resumeKnowledgeAIReviewBatch: (id: string) =>
    request<KnowledgeAIReviewBatch>('/api/ai-review-batches/' + encodeURIComponent(id) + '/resume',
      { method: 'POST' }),
  aiSettings: () => request<AISettings>('/api/settings/ai'),
  saveAISettings: (body: AISettingsPatch) =>
    request<AISettings>('/api/settings/ai', {method:'PATCH', body:JSON.stringify(body)}),
  testAIConnection: (provider:'mimo'|'ollama') =>
    request<{provider:string;ok:boolean;message:string}>('/api/settings/ai/test?provider='+provider,
      {method:'POST'}),
  taskCenter: () => request<TaskCenter>('/api/task-center'),
  markTaskNotificationsRead: () =>
    request<{ok:boolean}>('/api/task-center/notifications/read', {method:'POST'}),
  batchExtractions: (docId: string) =>
    request<BatchExtraction[]>('/api/documents/'+encodeURIComponent(docId)+'/batch-extractions'),
  startBatchExtraction: (docId: string, options: {
    provider: AIProviderId; pages_per_batch: number; include_visual: boolean;
    page_start?: number; page_end?: number
  }) => request<BatchExtraction>('/api/documents/'+encodeURIComponent(docId)+'/batch-extractions',
      {method:'POST',body:JSON.stringify(options)}),
  batchExtraction: (id: string) =>
    request<BatchExtraction>('/api/batch-extractions/'+encodeURIComponent(id)),
  stopBatchExtraction: (id: string) =>
    request<BatchExtraction>('/api/batch-extractions/'+encodeURIComponent(id)+'/stop',
      {method:'POST'}),
  resumeBatchExtraction: (id: string) =>
    request<BatchExtraction>('/api/batch-extractions/'+encodeURIComponent(id)+'/resume',
      {method:'POST'}),
  chapters: (courseId: string) =>
    request<Chapter[]>('/api/courses/' + encodeURIComponent(courseId) + '/chapters'),
  createChapter: (courseId: string, data: { title: string; parent_chapter_id?: string | null; ordinal?: number }) =>
    request<Chapter>('/api/courses/' + encodeURIComponent(courseId) + '/chapters',
      { method: 'POST', body: JSON.stringify(data) }),
  assignKnowledgeChapter: (id: string, chapterId: string | null) =>
    request<KnowledgePointDetail>('/api/knowledge-points/' + encodeURIComponent(id),
      { method: 'PATCH', body: JSON.stringify({ chapter_id: chapterId }) }),
  bridgePreview: (courseId: string, limit = 30, groupSize = 12) =>
    request<BridgePreview>('/api/courses/'+encodeURIComponent(courseId)
      +'/relation-batches/bridge-preview?limit='+limit+'&group_size='+groupSize),
  relationLive: (jobId: string) =>
    request<RelationLive>('/api/relation-batches/'+encodeURIComponent(jobId)+'/live'),
  relationBatches: (courseId: string) =>
    request<RelationBatch[]>('/api/courses/'+encodeURIComponent(courseId)+'/relation-batches'),
  startRelationBatch: (courseId: string, options: {
    provider: AIProviderId; max_focus_points: number; per_focus: number;
    mode: 'single' | 'grouped' | 'bridge'; group_size: number; confirm_large_run: boolean
  }) => request<RelationBatch>('/api/courses/'+encodeURIComponent(courseId)+'/relation-batches',
       { method: 'POST', body: JSON.stringify(options) }),
  stopRelationBatch: (jobId: string) =>
    request<RelationBatch>('/api/relation-batches/'+encodeURIComponent(jobId)+'/stop',
       { method:'POST' }),
  resumeRelationBatch: (jobId: string) =>
    request<RelationBatch>('/api/relation-batches/'+encodeURIComponent(jobId)+'/resume',
       { method:'POST' }),
  relationBulkPreview: (courseId: string) =>
    request<RelationBulkPreview>('/api/courses/'+encodeURIComponent(courseId)+'/relations/bulk-review-preview'),
  approveRelationTypes: (courseId: string, types: RelationType[], includeVisual = false) =>
    request<{approved:number;skipped:number;cycles:number;visual:number;approved_ids:string[]}>(
      '/api/courses/'+encodeURIComponent(courseId)+'/relations/bulk-approve',
      { method:'POST',body:JSON.stringify({
         confirmed:true,types,include_visual_sources:includeVisual
      }) }),
  relations: (courseId: string) =>
    request<RelationSummary[]>('/api/courses/' + encodeURIComponent(courseId) + '/knowledge-relations'),
  relationPrompt: (courseId: string, options: RelationTaskOptions) =>
    request<{ prompt: string; point_count: number; source_chunks: number; privacy_warning: string }>(
      '/api/courses/' + encodeURIComponent(courseId) + '/relations/prompt',
      { method: 'POST', body: JSON.stringify(options) }),
  importRelations: (courseId: string, options: RelationTaskOptions & { response_text: string }) =>
    request<RelationImportResult>('/api/courses/' + encodeURIComponent(courseId) + '/relations/import',
      { method: 'POST', body: JSON.stringify(options) }),
  generateRelations: (courseId: string, options: RelationTaskOptions & { provider: AIProviderId }) =>
    request<RelationImportResult>('/api/courses/' + encodeURIComponent(courseId) + '/relations/generate',
      { method: 'POST', body: JSON.stringify(options) }),
  createRelation: (courseId: string, relation: {
    source_kp_id: string
    target_kp_id: string
    relation_type: RelationType
    rationale: string
    source_chunk_id: string
    quote: string
  }) => request<{id:string; review_status:'pending'}>(
    '/api/courses/' + encodeURIComponent(courseId) + '/relations/manual',
    { method: 'POST', body: JSON.stringify(relation) }),
  reviewRelation: (id: string, decision: 'approved' | 'rejected') =>
    request<{id:string; review_status:'approved' | 'rejected'}>(
      '/api/knowledge-relations/' + encodeURIComponent(id) + '/review',
      { method: 'POST', body: JSON.stringify({ decision }) }),
  studyPath: (courseId: string, limit = 12) =>
    request<StudyPath>('/api/courses/' + encodeURIComponent(courseId) + '/study-path?limit=' + limit),
  hfutSourceCourses: () =>
    request<HfutSourceCourse[]>('/api/external-sources/hfut-cs-online/courses'),
  previewHfutSourceImport: (courseId: string, sourceCourseId: string) =>
    request<HfutSourceImportPreview>('/api/courses/' + encodeURIComponent(courseId)
      + '/external-sources/hfut-cs-online/' + encodeURIComponent(sourceCourseId) + '/preview'),
  importHfutSourceCourse: (courseId: string, sourceCourseId: string) =>
    request<HfutSourceImportResult>('/api/courses/' + encodeURIComponent(courseId)
      + '/external-sources/hfut-cs-online/' + encodeURIComponent(sourceCourseId) + '/import',
      {method:'POST',body:JSON.stringify({confirmed:true})}),
  previewSourceChapters: (courseId: string) =>
    request<PDFSourceChapterPreview>('/api/courses/' + encodeURIComponent(courseId)
      + '/source-chapters/preview'),
  applySourceChapters: (courseId: string, mappings: PDFSourceChapterMapping[]) =>
    request<PDFSourceChapterResult>('/api/courses/' + encodeURIComponent(courseId)
      + '/source-chapters/apply', {
        method: 'POST', body: JSON.stringify({ confirmed: true, mappings }),
      }),
  knowledgeGraph: (courseId: string, options: { limit?: number, include_pending?: boolean } = {}) => {
    const params = new URLSearchParams()
    params.set('limit', String(options.limit ?? 300))
    params.set('include_pending', String(options.include_pending ?? true))
    return request<KnowledgeGraph>('/api/courses/' + encodeURIComponent(courseId)
      + '/knowledge-graph?' + params.toString()).then(graph => {
      // Geometry, colors and filters must follow the same evidence threshold as the report.
      graph.nodes.forEach(node => { node.mastery = node.display_mastery ?? null })
      return graph
    })
  },
  health: () => request<{ status: string }>('/health'),
  courses: () => request<Course[]>('/api/courses'),
  questions: (courseId: string) => request<QuestionSummary[]>(
    '/api/courses/' + encodeURIComponent(courseId) + '/questions',
  ),
  report: (courseId: string) => request<LearningReport>(
    '/api/courses/' + encodeURIComponent(courseId) + '/learning-report',
  ),
  quizAvailability: (courseId: string, options: {
    mode: 'normal' | 'adaptive' | 'blind'
    questionTypes: QuizItem['question_type'][]
    unansweredOnly: boolean
  }) => {
    const params = new URLSearchParams({
      mode: options.mode === 'blind' ? 'normal' : options.mode,
      source: options.mode === 'blind' ? 'pending' : 'approved',
      unanswered_only: String(options.unansweredOnly),
    })
    options.questionTypes.forEach(type => params.append('question_types', type))
    return request<{ available: number }>(
      '/api/courses/' + encodeURIComponent(courseId) + '/quiz-availability?' + params.toString(),
    )
  },
  startQuiz: (courseId: string, count: number, mode: 'normal' | 'adaptive' | 'blind' = 'normal',
    options?: { reviewOnly?: boolean; focusId?: string; questionTypes?: QuizItem['question_type'][]; unansweredOnly?: boolean }) => request<QuizSession>(
    '/api/courses/' + encodeURIComponent(courseId) + '/quiz-sessions',
    { method: 'POST', body: JSON.stringify({
      count, mode: mode === 'blind' ? 'normal' : mode,
      source: mode === 'blind' ? 'pending' : 'approved',
      question_types: options?.questionTypes,
      focus_id: options?.focusId,
      review_only: options?.reviewOnly ?? false,
      unanswered_only: options?.unansweredOnly ?? false,
    }) },
  ),
  tutor: (id: string, question: string, provider: 'ollama' | 'mimo' | 'guide') =>
    request<{answer: string; source: {document_id: string; media_type: string; original_filename: string; page_start: number; excerpt: string} | null}>(
      '/api/quiz-items/' + encodeURIComponent(id) + '/tutor',
      { method: 'POST', body: JSON.stringify({question, provider}) }),
  quiz: (sessionId: string) => request<QuizSession>(
    '/api/quiz-sessions/' + encodeURIComponent(sessionId),
  ),
  answer: (quizItemId: string, body: {
    client_request_id: string
    response: string | boolean | string[]
    elapsed_ms: number
  }) => request<AnswerFeedback>(
    '/api/quiz-items/' + encodeURIComponent(quizItemId) + '/answer',
    { method: 'POST', body: JSON.stringify(body) },
  ),

  evaluateShortAnswer: (quizItemId: string, mode: 'self' | 'ai',
      options: {verdict?: 'learned'|'not_learned';provider?: AIProviderId} = {}) =>
    request<ShortAnswerEvaluation>('/api/quiz-items/' + encodeURIComponent(quizItemId) +
      '/short-answer-review', {method:'POST',body:JSON.stringify({mode,...options})}),
  
  createCourse: (data: {title:string;description?:string|null;code?:string|null}) =>
    request<Course>('/api/courses', {method:'POST',body:JSON.stringify(data)}),
  uploadDocument: (courseId: string, file: File) => {
    const form = new FormData()
    form.append('file',file,file.name)
    return request<DocumentUploadResult>('/api/courses/' + encodeURIComponent(courseId) + '/documents',
      {method:'POST',body:form})
  },
  documentQuality: (docId: string) =>
    request<DocumentQuality>('/api/documents/' + encodeURIComponent(docId) + '/quality'),
  documentChunks: (docId: string, limit = 50, offset = 0) =>
    request<DocumentChunk[]>('/api/documents/' + encodeURIComponent(docId) +
      '/chunks?limit='+encodeURIComponent(String(limit))+'&offset='+encodeURIComponent(String(offset))),
  extractKnowledge: (docId: string, options: {
    page_start:number; page_end:number; include_visual:boolean; provider?: AIProviderId
  }) => request<ExtractKnowledgeResult>('/api/documents/'+encodeURIComponent(docId)+'/extract-knowledge',
       {method:'POST',body:JSON.stringify(options)}),
  documents: (courseId: string) => request<CourseDocument[]>(
    '/api/courses/' + encodeURIComponent(courseId) + '/documents',
  ),
  externalQuestionPrompt: (kpId: string, data: { count: number; question_types: ('single_choice' | 'multiple_choice' | 'true_false' | 'short_answer')[] }) =>
    request<ExternalPrompt>('/api/knowledge-points/' + encodeURIComponent(kpId) + '/external-question-prompt',
      { method: 'POST', body: JSON.stringify(data) }),
  importExternalQuestions: (kpId: string, data: { count: number; question_types: ('single_choice' | 'multiple_choice' | 'true_false' | 'short_answer')[]; response_text: string }) =>
    request<ExternalQuestionImportResult>('/api/knowledge-points/' + encodeURIComponent(kpId) + '/import-external-questions',
      { method: 'POST', body: JSON.stringify(data) }),
  externalKnowledgePrompt: (docId: string, data: { page_start: number; page_end: number }) =>
    request<ExternalPrompt>('/api/documents/' + encodeURIComponent(docId) + '/external-knowledge-prompt',
      { method: 'POST', body: JSON.stringify(data) }),
  importExternalKnowledge: (docId: string, data: { page_start: number; page_end: number; response_text: string }) =>
    request<ExternalKnowledgeImportResult>('/api/documents/' + encodeURIComponent(docId) + '/import-external-knowledge',
      { method: 'POST', body: JSON.stringify(data) }),
  knowledgePoints: (courseId: string) => request<KnowledgePoint[]>(
    '/api/courses/' + encodeURIComponent(courseId) + '/knowledge-points',
  ),
  knowledgePoint: (id: string) => request<KnowledgePointDetail>(
    '/api/knowledge-points/' + encodeURIComponent(id),
  ),
  updateKnowledgePoint: (id: string, update: { canonical_name?: string; summary?: string | null; difficulty?: number | null }) =>
    request<KnowledgePointDetail>('/api/knowledge-points/' + encodeURIComponent(id),
      { method: 'PATCH', body: JSON.stringify(update) }),
  reviewKnowledgePoint: (id: string, decision: 'approved' | 'rejected') =>
    request<{ id: string; review_status: ReviewStatus }>(
      '/api/knowledge-points/' + encodeURIComponent(id) + '/review',
      { method: 'POST', body: JSON.stringify({ decision }) }),
  aiProviders: () => request<AIProviderStatus>('/api/ai/providers'),
  questionQuality: (courseId: string, chapterId: string | null = null) =>
    request<QuestionQuality>('/api/courses/' + encodeURIComponent(courseId) +
      '/question-quality' + (chapterId ? '?chapter_id=' + encodeURIComponent(chapterId) : '')),
  qMatrix: (courseId: string, offset=0, limit=100, chapterId: string | null = null) =>
    request<QMatrixPage>('/api/courses/' + encodeURIComponent(courseId) +
      '/q-matrix?offset=' + offset + '&limit=' + limit +
      (chapterId ? '&chapter_id=' + encodeURIComponent(chapterId) : '')),
  questionBatchPreview: (courseId: string, groupSize: number, chapterId: string | null) =>
    request<QuestionBatchPreview>('/api/courses/' + encodeURIComponent(courseId) +
      '/question-batches/preview?group_size=' + groupSize +
      (chapterId ? '&chapter_id=' + encodeURIComponent(chapterId) : '')),
  questionBatches: (courseId: string) =>
    request<QuestionBatch[]>('/api/courses/' + encodeURIComponent(courseId) + '/question-batches'),
  startQuestionBatch: (courseId: string, options: QuestionBatchRequest) =>
    request<QuestionBatch>('/api/courses/' + encodeURIComponent(courseId) + '/question-batches',
      { method: 'POST', body: JSON.stringify(options) }),
  stopQuestionBatch: (batchId: string) =>
    request<QuestionBatch>('/api/question-batches/' + encodeURIComponent(batchId) + '/stop',
      { method: 'POST' }),
  resumeQuestionBatch: (batchId: string) =>
    request<QuestionBatch>('/api/question-batches/' + encodeURIComponent(batchId) + '/resume',
      { method: 'POST' }),
  generateQuestions: (id: string, options: { count: number; question_types: ('single_choice' | 'multiple_choice' | 'true_false' | 'short_answer')[]; provider?: AIProviderId }) =>
    request<GenerationResult>('/api/knowledge-points/' + encodeURIComponent(id) + '/generate-questions',
      { method: 'POST', body: JSON.stringify(options) }),
  questionVersion: (id: string) => request<QuestionVersion>(
    '/api/question-versions/' + encodeURIComponent(id),
  ),
  questionBulkApprovalPreview: (courseId: string) =>
    request<QuestionBulkApprovalPreview>('/api/courses/'+encodeURIComponent(courseId)+
      '/questions/bulk-approval-preview'),
  approveQuestionsBulk: (courseId: string, ids: string[]) =>
    request<QuestionBulkApprovalResult>('/api/courses/'+encodeURIComponent(courseId)+
      '/questions/bulk-approve', {method:'POST',body:JSON.stringify({
        question_version_ids:ids, confirmed:true, accept_unverified_answers:true,
      })}),
  labelSkill: (id: string, skill: CognitiveSkill) =>
    request<{skill: CognitiveSkill}>('/api/question-versions/' + encodeURIComponent(id) + '/skill',
      {method: 'PUT', body: JSON.stringify({skill})}),
  reviewQuestion: (id: string, decision: 'approved' | 'rejected') =>
    request<{ id: string; review_status: ReviewStatus }>(
      '/api/question-versions/' + encodeURIComponent(id) + '/review',
      { method: 'POST', body: JSON.stringify({ decision }) }),
  reviseQuestion: (id: string, update: QuestionRevision) =>
    request<QuestionVersion>('/api/question-versions/' + encodeURIComponent(id) + '/revise',
      { method: 'POST', body: JSON.stringify(update) }),
  questionVersions: (id: string) => request<QuestionVersion[]>(
    '/api/questions/' + encodeURIComponent(id) + '/versions',
  ),
}

export interface PracticeStep {
  id: string
  name: string
  available: number
  reason: string
  prediction: number | null
  prediction_model: ForecastModel | null
  prediction_weight: number | null
  source: {document_id: string; media_type: string; filename: string; page: number; excerpt: string} | null
}

export interface ReviewTopic { id: string; name: string; count: number; repeated: number }

export interface Insights {
  review: { available: number; topics: ReviewTopic[] }
  path: PracticeStep[]
  scores: ForecastReport
  coverage: {
    by_point: Record<string, number>
    eligible: number; covered: number; ready: number; minimum: number
    gaps: Pick<PracticeStep, 'id' | 'name' | 'available'>[]
  }
  behavior: {
    days: number; timed: number; ms: number; median_ms: number | null
    repeat_errors: number; recovered: number; unresolved: number
    skills: {skill: CognitiveSkill; n: number; correct: number; unique: number}[]
    levels: {difficulty: number; n: number; correct: number; ms: number}[]
    trend: {date: string; n: number; correct: number}[]
  }
}
