import type { UserInfo } from '../types'

/** 与后端 app/core/permissions.py 的 STAFF_SCOPES / SCOPE_LABELS 保持一致 */
export const STAFF_SCOPE_OPTIONS = [
  { value: 'repair', label: '寝室报修' },
  { value: 'ticket', label: '转人工工单' },
  { value: 'reservation', label: '图书馆预约' },
  { value: 'lostfound', label: '失物招领审核' },
  { value: 'notice', label: '校园公告' },
  { value: 'knowledge', label: '知识库文档' },
] as const

export type StaffScope = (typeof STAFF_SCOPE_OPTIONS)[number]['value']

export const STAFF_SCOPES: StaffScope[] = STAFF_SCOPE_OPTIONS.map((item) => item.value)

/** 各业务域的默认落地页（员工登录后按首个可用域进入） */
const LANDING_BY_SCOPE: Record<StaffScope, string> = {
  repair: '/services?tab=repairs',
  ticket: '/admin/tickets',
  reservation: '/services?tab=reservations',
  lostfound: '/services?tab=lostfound',
  notice: '/notices',
  knowledge: '/documents',
}

type ScopeUser = Pick<UserInfo, 'role' | 'staff_scope'>

/** 解析用户实际可用的业务域（admin 视为全部；student 恒为空） */
export function userScopes(user: ScopeUser | null | undefined): StaffScope[] {
  if (!user) return []
  if (user.role === 'admin') return [...STAFF_SCOPES]
  if (user.role !== 'staff') return []
  const owned = new Set(
    (user.staff_scope || '')
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean),
  )
  return STAFF_SCOPES.filter((scope) => owned.has(scope))
}

/** 是否拥有某个业务域（admin 恒通过） */
export function hasScope(user: ScopeUser | null | undefined, scope: string): boolean {
  if (!user) return false
  if (user.role === 'admin') return true
  if (user.role !== 'staff') return false
  return userScopes(user).includes(scope as StaffScope)
}

/** 登录后的默认落地页：staff 进自己域的第一个可用页面，其他角色进问答页 */
export function landingRoute(user: ScopeUser | null | undefined): string {
  if (!user || user.role !== 'staff') return '/chat'
  const scopes = userScopes(user)
  const first = STAFF_SCOPES.find((scope) => scopes.includes(scope))
  return first ? LANDING_BY_SCOPE[first] : '/chat'
}

export function scopeLabel(scope: string): string {
  return STAFF_SCOPE_OPTIONS.find((item) => item.value === scope)?.label || scope
}
