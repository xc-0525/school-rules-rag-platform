import { getCurrentScope, onScopeDispose, ref, type Ref } from 'vue'
import { cancelAgentAction, confirmAgentAction, invokeAgentAction } from '../api/client'
import type { AgentConfirmation } from '../types'

export interface UseConfirmationOptions {
  /** 用户确认且后端执行成功后的回调（可用于刷新列表/提示） */
  onExecuted?: (payload: AgentConfirmation) => void | Promise<void>
  /** 用户取消后的回调 */
  onCancelled?: (payload: AgentConfirmation | null) => void
  /** 发起/确认失败时的统一错误回调 */
  onError?: (message: string) => void
}

export interface UseConfirmationReturn {
  visible: Ref<boolean>
  loading: Ref<boolean>
  request: Ref<AgentConfirmation | null>
  run: (action: string, params?: Record<string, unknown>) => Promise<AgentConfirmation | null>
  confirm: () => Promise<void>
  cancel: () => Promise<void>
}

/**
 * 通用「Agent 动作 + 用户确认」组合式封装（原子模块，与业务逻辑完全解耦）。
 *
 * 任何业务页面只需 `await run(action, params)`：
 * 1. 调用标准接口发起动作（此时不会执行任何业务写入）；
 * 2. 打开确认组件等待用户显式确认；
 * 3. 用户确认 → 调用确认接口执行并原子返回结果；取消 → 调用取消接口；
 * 业务方无需重复实现「发起 → 二次确认 → 执行/取消 → 错误提示」流程。
 */
export function useConfirmation(options: UseConfirmationOptions = {}): UseConfirmationReturn {
  const visible = ref(false)
  const loading = ref(false)
  const request = ref<AgentConfirmation | null>(null)
  let resolver: ((result: AgentConfirmation | null) => void) | null = null

  function settle(result: AgentConfirmation | null) {
    visible.value = false
    request.value = null
    const resolve = resolver
    resolver = null
    resolve?.(result)
  }

  async function run(
    action: string,
    params: Record<string, unknown> = {},
  ): Promise<AgentConfirmation | null> {
    if (loading.value) {
      options.onError?.('已有操作正在处理中，请稍候')
      return null
    }
    // 弹窗等待用户决策期间 loading 已复位；此时再次发起会覆盖 resolver 并导致旧 Promise 悬挂
    if (resolver) {
      options.onError?.('请先处理当前确认弹窗')
      return null
    }
    loading.value = true
    let pending: AgentConfirmation
    try {
      pending = await invokeAgentAction(action, params)
    } catch (error: any) {
      options.onError?.(error?.message || String(error))
      return null
    } finally {
      loading.value = false
    }
    request.value = pending
    visible.value = true
    return await new Promise<AgentConfirmation | null>((resolve) => {
      resolver = resolve
    })
  }

  async function confirm(): Promise<void> {
    const current = request.value
    if (!current || loading.value) return
    loading.value = true
    try {
      const done = await confirmAgentAction(current.confirmation_id)
      await options.onExecuted?.(done)
      settle(done)
    } catch (error: any) {
      options.onError?.(error?.message || String(error))
      settle(null)
    } finally {
      loading.value = false
    }
  }

  async function cancel(): Promise<void> {
    const current = request.value
    if (!current || loading.value) {
      settle(null)
      return
    }
    loading.value = true
    try {
      const cancelled = await cancelAgentAction(current.confirmation_id)
      options.onCancelled?.(cancelled)
    } catch {
      /* 取消失败（例如已过期）也直接关闭弹窗，不阻塞用户操作 */
    } finally {
      loading.value = false
      settle(null)
    }
  }

  // 组件卸载时回收悬挂的确认请求，避免旧 Promise 永不结束 / 后端确认记录闲置到过期
  if (getCurrentScope()) {
    onScopeDispose(() => {
      const pending = request.value
      if (pending) {
        void cancelAgentAction(pending.confirmation_id).catch(() => undefined)
      }
      if (resolver) settle(null)
    })
  }

  return { visible, loading, request, run, confirm, cancel }
}
