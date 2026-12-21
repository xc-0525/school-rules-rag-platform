import type {
  AdminUserCreate,
  AdminUserItem,
  AdminUserPage,
  AdminUserUpdate,
  AgentActionPage,
  AgentConfirmation,
  AvailabilityInfo,
  ConversationDetail,
  ConversationPage,
  DocumentItem,
  FeedbackItem,
  FeedbackPage,
  HealthInfo,
  LocationItem,
  LoginResponse,
  LostFoundItem,
  NoticeCategoryOption,
  NoticeItem,
  OcrStatus,
  OnlineUserPage,
  OverviewData,
  RepairItem,
  ReservationItem,
  TicketItem,
  TicketPage,
  UnmatchedPage,
  UploadedImage,
  UploadResult,
  UserInfo,
} from '../types'
import { clearSession, getToken } from '../utils/session'

const BASE = (import.meta as any).env?.VITE_API_BASE ?? ''
const OFFLINE_HINT = '无法连接后端服务，请确认后端已启动（默认 http://127.0.0.1:8000）后重试'

/** 浏览器网络层失败统一转成可读提示，避免页面只显示生硬的 "Failed to fetch" */
async function safeFetch(...args: Parameters<typeof fetch>): Promise<Response> {
  try {
    return await fetch(...args)
  } catch (error) {
    if (error instanceof TypeError) {
      throw new Error(OFFLINE_HINT)
    }
    throw error
  }
}

function withAuth(headersInit?: HeadersInit): Headers {
  const headers = new Headers(headersInit)
  const token = getToken()
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  return headers
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response = await safeFetch(BASE + path, { ...init, headers: withAuth(init?.headers) })

  // 429 只读请求自动重试一次：限流偶尔打满时不应让整页列表变空白
  if (response.status === 429 && (!init?.method || init.method === 'GET')) {
    const waitSec = Math.min(Math.max(Number(response.headers.get('Retry-After') || 2), 1), 10)
    await new Promise((resolve) => setTimeout(resolve, waitSec * 1000))
    response = await safeFetch(BASE + path, { ...init, headers: withAuth(init?.headers) })
  }

  if (response.status === 401 && !path.includes('/auth/login')) {
    clearSession()
    if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
      window.location.href = '/login'
    }
  }

  if (!response.ok) {
    let message = `HTTP ${response.status}`
    try {
      const data = await response.json()
      // 409 等冲突的 detail 是对象（{message, conflict_reservation_id}），取 message 避免 [object Object]
      const detail = data.detail ?? data.message
      message = typeof detail === 'object' && detail !== null ? detail.message || message : detail || message
    } catch {
      /* ignore */
    }
    throw new Error(message)
  }
  // 204 没有响应体（删除类接口），直接返回，避免 json() 解析空串报错
  if (response.status === 204) {
    return undefined as T
  }
  return (await response.json()) as T
}

export function fetchHealth(): Promise<HealthInfo> {
  return request<HealthInfo>('/health')
}

// ---------------- 登录 / 鉴权 ----------------
export function login(username: string, password: string): Promise<LoginResponse> {
  return request<LoginResponse>('/api/v1/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
}

export function fetchMe(): Promise<UserInfo> {
  return request<UserInfo>('/api/v1/auth/me')
}

export function register(
  username: string,
  password: string,
  nickname?: string,
  educationLevel?: string,
): Promise<LoginResponse> {
  return request<LoginResponse>('/api/v1/auth/register', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      username,
      password,
      nickname: nickname || undefined,
      education_level: educationLevel || undefined,
    }),
  })
}

/** N-20：本人补全身份画像；服务端会换发带新画像的 token */
export function updateProfile(payload: {
  education_level?: string
  college?: string
  grade?: string
}): Promise<LoginResponse> {
  return request<LoginResponse>('/api/v1/auth/profile', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function logout(): Promise<{ logged_out: boolean }> {
  return request('/api/v1/auth/logout', { method: 'POST' })
}

// ---------------- 会话 ----------------
export function fetchConversations(
  params: { limit?: number; offset?: number; keyword?: string } = {},
): Promise<ConversationPage> {
  const query = new URLSearchParams()
  query.set('limit', String(params.limit ?? 10))
  query.set('offset', String(params.offset ?? 0))
  const keyword = (params.keyword ?? '').trim()
  if (keyword) query.set('keyword', keyword)
  return request<ConversationPage>(`/api/v1/conversations?${query.toString()}`)
}

export function fetchConversation(id: number): Promise<ConversationDetail> {
  return request<ConversationDetail>(`/api/v1/conversations/${id}`)
}

export function sendFeedback(messageId: number, rating: number, comment?: string): Promise<any> {
  return request(`/api/v1/messages/${messageId}/feedback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rating, comment }),
  })
}

// ---------------- 工单 ----------------
export function confirmTicket(payload: {
  title: string
  description: string
  category: string
}): Promise<{ ticket_no: string; status: string; reused: boolean }> {
  return request('/api/v1/tickets', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

/** 工单列表：学生=本人，管理员=全部（N-01） */
export function fetchTickets(query: {
  status?: string
  keyword?: string
  limit?: number
  offset?: number
} = {}): Promise<TicketPage> {
  const params = new URLSearchParams()
  if (query.status) params.set('status', query.status)
  if (query.keyword) params.set('keyword', query.keyword)
  if (query.limit) params.set('limit', String(query.limit))
  if (query.offset) params.set('offset', String(query.offset))
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return request<TicketPage>(`/api/v1/tickets${suffix}`)
}

export function fetchTicket(id: number): Promise<TicketItem> {
  return request<TicketItem>(`/api/v1/tickets/${id}`)
}

/** 流转：accept 受理 / process 记录进展 / close 关闭（备注必填） */
export function transitionTicket(
  id: number,
  action: 'accept' | 'process' | 'close',
  remark = '',
): Promise<TicketItem> {
  return request<TicketItem>(`/api/v1/tickets/${id}/transition`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, remark }),
  })
}

// ---------------- 反馈与未命中工作台（N-25） ----------------
export interface FeedbackQuery {
  rating?: number
  status?: string
  keyword?: string
  limit?: number
  offset?: number
}

export function fetchAdminFeedback(query: FeedbackQuery = {}): Promise<FeedbackPage> {
  const params = new URLSearchParams()
  if (query.rating) params.set('rating', String(query.rating))
  if (query.status) params.set('status', query.status)
  if (query.keyword) params.set('keyword', query.keyword)
  if (query.limit) params.set('limit', String(query.limit))
  if (query.offset) params.set('offset', String(query.offset))
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return request<FeedbackPage>(`/api/v1/admin/feedback${suffix}`)
}

export function transitionFeedback(
  id: number,
  action: 'attribute' | 'resolve' | 'verify',
  payload: { attribution?: string; remark?: string } = {},
): Promise<FeedbackItem> {
  return request<FeedbackItem>(`/api/v1/admin/feedback/${id}/transition`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, ...payload }),
  })
}

export interface UnmatchedQuery {
  days?: number
  status?: string
  keyword?: string
  limit?: number
  offset?: number
}

export function fetchUnmatched(query: UnmatchedQuery = {}): Promise<UnmatchedPage> {
  const params = new URLSearchParams()
  if (query.days) params.set('days', String(query.days))
  if (query.status) params.set('status', query.status)
  if (query.keyword) params.set('keyword', query.keyword)
  if (query.limit) params.set('limit', String(query.limit))
  if (query.offset) params.set('offset', String(query.offset))
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return request<UnmatchedPage>(`/api/v1/admin/unmatched${suffix}`)
}

export function markUnmatched(
  queryHash: string,
  payload: { status: 'pending' | 'ignored' | 'resolved'; remark?: string; query_text?: string },
): Promise<{ query_hash: string; status: string; status_label: string; remark: string | null }> {
  return request(`/api/v1/admin/unmatched/${queryHash}/mark`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

// ---------------- 运营看板（N-24） ----------------
export function fetchOverview(days = 7): Promise<OverviewData> {
  return request<OverviewData>(`/api/v1/admin/stats/overview?days=${days}`)
}

// ---------------- 校园公告 ----------------
export interface NoticeQuery {
  category?: string
  keyword?: string
  include_expired?: boolean
  limit?: number
}

export function fetchNotices(query: NoticeQuery = {}): Promise<NoticeItem[]> {
  const params = new URLSearchParams()
  if (query.category) params.set('category', query.category)
  if (query.keyword) params.set('keyword', query.keyword)
  if (query.include_expired) params.set('include_expired', 'true')
  if (query.limit) params.set('limit', String(query.limit))
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return request<NoticeItem[]>(`/api/v1/notices${suffix}`)
}

export function fetchNoticeCategories(): Promise<NoticeCategoryOption[]> {
  return request<NoticeCategoryOption[]>('/api/v1/notices/meta/categories')
}

/** OCR 引擎是否可用（扫描件 PDF 入库依赖它） */
export function fetchOcrStatus(): Promise<OcrStatus> {
  return request<OcrStatus>('/api/v1/documents/meta/ocr-status')
}

/** 顶部紧急横幅：urgent + 置顶 + 生效中的公告 */
export function fetchBannerNotices(limit = 3): Promise<NoticeItem[]> {
  return request<NoticeItem[]>(`/api/v1/notices/banner?limit=${limit}`)
}

export function createNotice(payload: Record<string, unknown>): Promise<NoticeItem> {
  return request<NoticeItem>('/api/v1/notices', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function updateNotice(id: number, payload: Record<string, unknown>): Promise<NoticeItem> {
  return request<NoticeItem>(`/api/v1/notices/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function deleteNotice(id: number): Promise<void> {
  return request<void>(`/api/v1/notices/${id}`, { method: 'DELETE' })
}

// ---------------- 文档 ----------------
export function fetchDocuments(): Promise<DocumentItem[]> {
  return request<DocumentItem[]>('/api/v1/documents')
}

export function deleteDocument(id: number): Promise<{ deleted: boolean; document_id: number }> {
  return request(`/api/v1/documents/${id}`, { method: 'DELETE' })
}

/** 原始字节流上传：浏览器不做 base64，服务端边收边落盘 */
export async function uploadDocumentRaw(
  file: File,
  options: { title?: string; replace?: boolean } = {},
): Promise<UploadResult> {
  const params = new URLSearchParams({
    filename: file.name,
    replace: String(options.replace ?? true),
  })
  if (options.title) params.set('title', options.title)

  const headers = withAuth()
  headers.set('Content-Type', 'application/octet-stream')

  const response = await safeFetch(`${BASE}/api/v1/documents/upload-raw?${params.toString()}`, {
    method: 'POST',
    headers,
    body: file,
  })
  if (response.status === 401) {
    clearSession()
    if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
      window.location.href = '/login'
    }
  }
  if (!response.ok) {
    let message = `HTTP ${response.status}`
    try {
      const data = await response.json()
      message = data.detail || message
    } catch {
      /* ignore */
    }
    throw new Error(message)
  }
  return (await response.json()) as UploadResult
}

export function uploadDocument(payload: {
  filename: string
  content?: string
  content_base64?: string
  title?: string
  replace?: boolean
}): Promise<UploadResult> {
  return request<UploadResult>('/api/v1/documents/upload', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ replace: true, ...payload }),
  })
}

// ---------------- 校园服务：报修 / 预约 / 失物招领 / 文档预览 ----------------

export function createRepair(payload: Record<string, unknown>): Promise<RepairItem> {
  return request<RepairItem>('/api/v1/repairs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchRepairs(
  status = '',
  opts: { keyword?: string; building?: string; limit?: number; offset?: number } = {},
): Promise<RepairItem[]> {
  const params = new URLSearchParams()
  if (status) params.set('status', status)
  // M-11：关键词/楼栋/分页都是可选参数，不传时行为与旧版完全一致
  if (opts.keyword) params.set('keyword', opts.keyword)
  if (opts.building) params.set('building', opts.building)
  if (opts.limit) params.set('limit', String(opts.limit))
  if (opts.offset) params.set('offset', String(opts.offset))
  const query = params.toString()
  return request<RepairItem[]>(`/api/v1/repairs${query ? `?${query}` : ''}`)
}

export function transitionRepair(
  id: number,
  action: 'process' | 'complete' | 'close' | 'cancel',
  remark = '',
): Promise<RepairItem> {
  return request<RepairItem>(`/api/v1/repairs/${id}/transition`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, remark }),
  })
}

export function fetchLocations(): Promise<LocationItem[]> {
  return request<LocationItem[]>('/api/v1/reservations/locations')
}

export function fetchAvailability(locationId: number, date: string): Promise<AvailabilityInfo> {
  return request<AvailabilityInfo>(
    `/api/v1/reservations/availability?location_id=${locationId}&date=${date}`,
  )
}

export function fetchReservations(
  opts: { date_from?: string; date_to?: string; limit?: number; offset?: number } = {},
): Promise<ReservationItem[]> {
  const params = new URLSearchParams()
  // M-12：日期范围与分页可选，不传时行为与旧版一致
  if (opts.date_from) params.set('date_from', opts.date_from)
  if (opts.date_to) params.set('date_to', opts.date_to)
  if (opts.limit) params.set('limit', String(opts.limit))
  if (opts.offset) params.set('offset', String(opts.offset))
  const query = params.toString()
  return request<ReservationItem[]>(`/api/v1/reservations${query ? `?${query}` : ''}`)
}

export function createReservation(payload: {
  location_id: number
  res_date: string
  slot: string
}): Promise<ReservationItem> {
  return request<ReservationItem>('/api/v1/reservations', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function transitionReservation(
  id: number,
  action: 'cancel' | 'fulfill' | 'no_show',
  remark = '',
): Promise<ReservationItem> {
  return request<ReservationItem>(`/api/v1/reservations/${id}/${action}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ remark }),
  })
}

export function fetchLostFound(
  scope = 'public',
  kind = '',
  opts: { keyword?: string; limit?: number; offset?: number } = {},
): Promise<LostFoundItem[]> {
  const params = new URLSearchParams({ scope })
  if (kind) params.set('kind', kind)
  // M-13：关键词与分页可选
  if (opts.keyword) params.set('keyword', opts.keyword)
  if (opts.limit) params.set('limit', String(opts.limit))
  if (opts.offset) params.set('offset', String(opts.offset))
  return request<LostFoundItem[]>(`/api/v1/lost-found?${params}`)
}

export function createLostFound(payload: Record<string, unknown>): Promise<LostFoundItem> {
  return request<LostFoundItem>('/api/v1/lost-found', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function reviewLostFound(
  id: number,
  action: 'approve' | 'reject' | 'remove',
  remark = '',
): Promise<LostFoundItem> {
  return request<LostFoundItem>(`/api/v1/lost-found/${id}/review`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, remark }),
  })
}

export function resolveLostFound(id: number): Promise<LostFoundItem> {
  return request<LostFoundItem>(`/api/v1/lost-found/${id}/resolve`, { method: 'POST' })
}

export function uploadLostFoundImage(file: File): Promise<UploadedImage> {
  const form = new FormData()
  form.append('file', file)
  return request<UploadedImage>('/api/v1/lost-found/images', { method: 'POST', body: form })
}

/**
 * 带 Authorization 拉取受保护资源为 objectURL（图片/文档预览共用）。
 * <img>/window.open 无法带请求头，所以先取 blob 再转 URL；调用方负责 revoke。
 */
export async function fetchAuthedObjectUrl(path: string): Promise<string> {
  const response = await safeFetch(`${BASE}${path}`, { headers: withAuth() })
  if (response.status === 401) {
    clearSession()
    if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
      window.location.href = '/login'
    }
    throw new Error('登录已过期')
  }
  if (!response.ok) {
    let message = `HTTP ${response.status}`
    try {
      const data = await response.json()
      message = data.detail?.message || data.detail || message
    } catch {
      /* ignore */
    }
    throw new Error(typeof message === 'string' ? message : '加载失败')
  }
  const blob = await response.blob()
  return URL.createObjectURL(blob)
}

/**
 * 文档在线预览：返回 objectURL 供新窗口打开（415 = 类型不支持内嵌）。
 * 调用方负责 URL.revokeObjectURL。
 */
export async function fetchDocumentPreviewUrl(id: number): Promise<string> {
  const response = await safeFetch(`${BASE}/api/v1/documents/${id}/preview`, {
    headers: withAuth(),
  })
  if (response.status === 415) {
    let detail: any = null
    try {
      detail = (await response.json()).detail
    } catch {
      /* ignore */
    }
    throw Object.assign(new Error(detail?.message || '该类型不支持在线预览'), {
      unsupported: true,
      suffix: detail?.suffix || '',
    })
  }
  if (response.status === 401) {
    clearSession()
    if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
      window.location.href = '/login'
    }
    throw new Error('登录已过期')
  }
  if (!response.ok) {
    let message = `HTTP ${response.status}`
    try {
      const data = await response.json()
      message = data.detail?.message || data.detail || message
    } catch {
      /* ignore */
    }
    throw new Error(typeof message === 'string' ? message : '预览失败')
  }
  const blob = await response.blob()
  return URL.createObjectURL(blob)
}

// ---------------- 用户账号管理（仅管理员） ----------------
export function fetchAdminUsers(params: {
  keyword?: string
  role?: string
  status?: number | null
  limit?: number
  offset?: number
}): Promise<AdminUserPage> {
  const query = new URLSearchParams()
  if (params.keyword) query.set('keyword', params.keyword)
  if (params.role) query.set('role', params.role)
  if (params.status === 0 || params.status === 1) query.set('status', String(params.status))
  query.set('limit', String(params.limit ?? 20))
  query.set('offset', String(params.offset ?? 0))
  return request<AdminUserPage>(`/api/v1/admin/users?${query.toString()}`)
}

export function updateAdminUser(id: number, payload: AdminUserUpdate): Promise<AdminUserItem> {
  return request<AdminUserItem>(`/api/v1/admin/users/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function createAdminUser(payload: AdminUserCreate): Promise<AdminUserItem> {
  return request<AdminUserItem>('/api/v1/admin/users', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

// ---------------- 在线用户（管理员） ----------------
export function fetchOnlineUsers(activeWithinMinutes = 30): Promise<OnlineUserPage> {
  return request<OnlineUserPage>(
    `/api/v1/admin/online-users?active_within_minutes=${encodeURIComponent(String(activeWithinMinutes))}`,
  )
}

// ---------------- Agent 标准化动作 & 用户确认 ----------------
export function fetchAgentActions(): Promise<AgentActionPage> {
  return request<AgentActionPage>('/api/v1/agent/actions')
}

/** 发起动作：只会返回待确认请求，不直接执行业务操作 */
export function invokeAgentAction(
  actionName: string,
  params: Record<string, unknown> = {},
): Promise<AgentConfirmation> {
  return request<AgentConfirmation>(`/api/v1/agent/actions/${encodeURIComponent(actionName)}/invoke`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ params }),
  })
}

export function getAgentConfirmation(confirmationId: string): Promise<AgentConfirmation> {
  return request<AgentConfirmation>(
    `/api/v1/agent/confirmations/${encodeURIComponent(confirmationId)}`,
  )
}

/** 用户确认后执行（后端原子领取执行权，重复/并发只执行一次） */
export function confirmAgentAction(confirmationId: string): Promise<AgentConfirmation> {
  return request<AgentConfirmation>(
    `/api/v1/agent/confirmations/${encodeURIComponent(confirmationId)}/confirm`,
    { method: 'POST' },
  )
}

export function cancelAgentAction(confirmationId: string): Promise<AgentConfirmation> {
  return request<AgentConfirmation>(
    `/api/v1/agent/confirmations/${encodeURIComponent(confirmationId)}/cancel`,
    { method: 'POST' },
  )
}

export function resetUserPassword(
  id: number,
  newPassword: string,
): Promise<AdminUserItem & { tokens_revoked: boolean; self_reset: boolean }> {
  return request(`/api/v1/admin/users/${id}/reset-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ new_password: newPassword }),
  })
}
